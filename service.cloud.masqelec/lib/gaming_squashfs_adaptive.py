"""Experimental single-reader background scheduling and durable cache lease.

No new IPC, service or cache of image contents. Production must supply the
existing session fence and multimedia observation, never trust UI flags.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import time

from . import gaming_squashfs_manifest as sq, gaming_squashfs_verity as dv
from . import quiesce as q
from .rclone_two_mount_journal import _sync
from .native_port_manifest import require

RECORD = "lease-v1"
SCHEMA = "squashfs-reservation/1"
REFERENCE_LINK_BPS = 100_000_000


def background_cap(config):
    """Logical read cap, not measured network speed or rclone bandwidth QoS.

    Only predictive profiles opt in to the nominal 100 Mbps ceiling.
    Never increase the signed cap; legacy profiles retain their exact policy.
    """
    cap = config["background_bytes_s"]
    if "background_priority_blocks" in config:
        cap = min(cap, REFERENCE_LINK_BPS//8)
    return cap


def reservation_record(token, descriptor, size, budget, reserve, image):
    require(isinstance(token, str) and re.fullmatch(r"[a-f0-9]{32}", token)
            and isinstance(descriptor, str) and re.fullmatch(r"[a-f0-9]{64}", descriptor)
            and all(type(n) is int and n >= 0 for n in (size, budget, reserve))
            and 0 < size and isinstance(image, str) and image.startswith("/"),
            "SQUASHFS_RESERVATION")
    return {"schema": SCHEMA, "token": token, "descriptor": descriptor,
            "size": size, "budget": budget, "reserve": reserve, "image": image,
            "work": "/run/masqelec-j4-"+token, "mapper": "masqelec-j4-"+token}


def validate_record(record):
    require(isinstance(record, dict), "SQUASHFS_RESERVATION")
    expected = reservation_record(*(record.get(k) for k in
        ("token", "descriptor", "size", "budget", "reserve", "image")))
    require(record == expected, "SQUASHFS_RESERVATION")
    return record


@contextmanager
def reservation(cache, record, *, free, absent, reclaim_seconds=0,
                reclaim_guard=lambda: None, clock=time.monotonic, sleep=time.sleep):
    """One exclusive lease per dedicated VFS cache. Durable before device creation.

    Never estimate cache coverage from allocation. On any failure, only
    release the ledger if independent kernel absence is proven. A previous
    interrupted lease is reconciled under the same lock, not via PID age.
    """
    validate_record(record)
    root = Path(cache)/".masqelec-reservation"
    with q._lock("lock", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
        old = q.read_state(root, RECORD)
        if old is not None:
            require(absent(validate_record(old)) is True, "SQUASHFS_RECOVERY_REQUIRED")
            (root/RECORD).unlink()
            _sync(root)
        require(absent(record) is True, "SQUASHFS_RECOVERY_REQUIRED")
        # rclone owns eviction. Never unlink VFS files or metadata, and do
        # not count sparse allocation as verified/reusable capacity.
        require(record["size"] <= record["budget"], "USB_REQUIRED")
        require(type(reclaim_seconds) is int and 0 <= reclaim_seconds <= 12,
                "SQUASHFS_RECLAIM_WINDOW")
        deadline = clock() + reclaim_seconds
        while not dv.admission(record["size"], budget=record["budget"], free=free(),
                               reserve=record["reserve"]):
            if clock() >= deadline:
                raise ValueError("USB_REQUIRED")
            reclaim_guard()
            sleep(min(1, max(0, deadline-clock())))
        if reclaim_seconds:
            reclaim_guard()
            require(absent(record) is True, "SQUASHFS_RECOVERY_REQUIRED")
            require(dv.admission(record["size"], budget=record["budget"], free=free(),
                                 reserve=record["reserve"]), "USB_REQUIRED")
        q.write_state(root, RECORD, record)
        try:
            yield
        finally:
            # Failed proof deliberately leaves durable lease for reconciliation.
            if absent(record) is True:
                (root/RECORD).unlink()
                _sync(root)
            else:
                raise RuntimeError("SQUASHFS_RECOVERY_REQUIRED")


def activity_allowed(kodi_probe, tvh_probe):
    """Adapters to the existing read-only activity decisions. Unknown = pause."""
    try:
        return kodi_probe().allowed is True and tvh_probe().allowed is True
    except Exception:
        return False


def rate_for(cap, *, media_idle, foreground_busy, cpu, iowait, adaptive=True, space_ok=True):
    """Hard priority gates apply even when the signed adaptive flag is false."""
    require(type(cap) is int and 0 <= cap <= 64*sq.MIB, "SQUASHFS_RATE")
    if space_ok is not True:
        return 0, "PRESSURE"
    if media_idle is not True:
        return 0, "MEDIA"
    if foreground_busy is not False:
        return 0, "FOREGROUND"
    if not all(type(v) in (float, int) and 0 <= v <= 100 for v in (cpu, iowait)):
        return 0, "PRESSURE_UNKNOWN"
    if cpu >= 90 or iowait >= 20 or (adaptive and (cpu >= 85 or iowait >= 15)):
        return 0, "PRESSURE"
    if adaptive and (cpu >= 65 or iowait >= 8):
        return max(1, cap//4) if cap else 0, "THROTTLED"
    return cap, "RUNNING"


class CpuPressure:
    """Cheap aggregate Linux CPU/iowait delta, no active probes or subprocesses."""
    def __init__(self, path="/proc/stat", *, clock=time.monotonic):
        self.path, self.clock = Path(path), clock
        self.last = self._read()
        self.when = clock()
        self.value = (None, None)

    def _read(self):
        with self.path.open() as stream:
            fields = stream.readline().split()
        require(fields[0] == "cpu" and len(fields) >= 9, "CPU_STATS")
        return tuple(int(x) for x in fields[1:9])

    def sample(self):
        try:
            now = self.clock()
            if now-self.when >= .25:
                current = self._read()
                delta = [a-b for a,b in zip(current, self.last)]
                self.last, self.when = current, now
                total = sum(delta)
                self.value = ((100*(total-delta[3]-delta[4])/total,
                               100*delta[4]/total)
                              if total > 0 and min(delta) >= 0 else (None, None))
            return self.value
        except (OSError, ValueError, IndexError):
            return None, None


def background(size, indices, read, *, cap, observe, guard=lambda: None,
               cancelled=lambda: False, progress=lambda n: None,
               on_state=lambda rate, reason: None, max_pause=120,
               clock=time.monotonic, sleep=time.sleep, pacing_guard=None):
    """Bounded single-reader. Re-evaluate policy between reads and while pacing.

    A running kernel/FUSE I/O cannot be preempted; priority means no new
    speculative read while busy, not kernel QoS. Rate caps logical reads.
    """
    require(type(cap) is int and 0 < cap <= 64*sq.MIB, "SQUASHFS_RATE")
    require(type(max_pause) is int and max_pause > 0, "SQUASHFS_PAUSE_LIMIT")
    pacing_guard = guard if pacing_guard is None else pacing_guard
    seen, done, previous = set(), 0, None

    def decision():
        nonlocal previous
        try:
            rate, reason = rate_for(cap, **observe())
        except (OSError, ValueError, TypeError):
            rate, reason = 0, "PRESSURE_UNKNOWN"
        if (rate, reason) != previous:
            on_state(rate, reason)
            previous = rate, reason
        return rate

    for i in indices:
        require(type(i) is int and 0 <= i < (size+sq.BLOCK-1)//sq.BLOCK
                and i not in seen, "SQUASHFS_RANGE")
        pause = clock()
        while True:
            if cancelled():
                return done, False
            guard()
            rate = decision()
            if rate:
                break
            if clock()-pause >= max_pause:
                return done, False
            sleep(.25)
        offset = i*sq.BLOCK
        length = min(sq.BLOCK, size-offset)
        started = clock()
        require(len(read(offset, length)) == length, "SQUASHFS_SHORT_READ")
        guard()
        seen.add(i)
        done += length
        progress(done)
        # No burst credit accumulates during idle/paused intervals.
        deadline = started + length/rate
        while clock() < deadline:
            if cancelled():
                return done, False
            pacing_guard()
            current = decision()
            if current and current < rate:
                rate = current
                deadline = max(deadline, started+length/rate)
            sleep(min(.25, max(0, deadline-clock())))
    return done, not cancelled()
