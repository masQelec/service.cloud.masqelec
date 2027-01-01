"""Opt-in local observations, never a source of authorization or validation.

Only scheduler reads are attributable here. Kernel game demand and rclone
transfer counters need independent, correlated collectors (not inferred).
"""
import os
from pathlib import Path
import re
import time

from . import native_port_manifest as native
from . import gaming_squashfs_adaptive as adaptive
from .rclone_two_mount_journal import _private_dir, _replace_private

SCHEMA = "gaming-runtime-evidence/1"
ENABLE = "squashfs-evidence-enable-v1"
REPORT = "squashfs-evidence-latest-v1.json"
BLOCK = 4 * 1024**2
MAX_EVENTS = 4096
MAX_BYTES = 2 * 1024**2
REFERENCE_LINK_BPS = adaptive.REFERENCE_LINK_BPS


def hardware():
    def model():
        try:
            with Path("/proc/device-tree/model").open("rb") as stream:
                raw = stream.read(257)
            if len(raw) > 256:
                return None
            value = raw.rstrip(b"\0").decode("utf-8")
            return value if value and value.isprintable() else None
        except (OSError, UnicodeError):
            return None
    info = os.uname()
    return {"model": model(), "kernel": info.release, "machine": info.machine}


def network_hint():
    """Passive, unverified default route hint; no address, MAC or SSID."""
    result = {"default_route_kind": None, "link_speed_bps": None}
    try:
        with Path("/proc/net/route").open() as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            return result
        rows = [r.split() for r in raw.splitlines()[1:]]
        names = {r[0] for r in rows if len(r) >= 8 and r[1] == "00000000"
                 and r[7] == "00000000" and int(r[3], 16) & 1}
        if len(names) != 1:
            return result
        name = names.pop()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name):
            return result
        base = Path("/sys/class/net")/name
        if (base/"wireless").is_dir():
            result["default_route_kind"] = "WIFI"
        elif (base/"device").exists() and (base/"type").read_text().strip() == "1":
            result["default_route_kind"] = "ETHERNET"
            speed = int((base/"speed").read_text())
            if 0 < speed <= 1000000:
                result["link_speed_bps"] = speed * 1000000
    except (OSError, ValueError, IndexError):
        pass
    return result


class Recorder:
    """Bounded in-memory event stream; no disk writes in scheduler hot path."""
    def __init__(self, state, body, port, target, *, warm, clock=time.monotonic_ns,
                 limit=MAX_EVENTS):
        self.clock = clock
        self.origin = clock()
        self.limit = min(MAX_EVENTS, max(0, limit))
        self.failed = False
        self.last = {}
        image = body["image"]
        config = body["profiles"][target]
        self.report = {
            "schema": SCHEMA, "producer": "R01-O12-B", "status": "PARTIAL", "validated": False,
            "identity": {
                "reservation": state["reservation"], "boot": state["boot"],
                "generation": state["generation"], "descriptor_sha256": state["squashfs_digest"],
                "game_id": state["game"], "manifest_digest": state["native"]["manifest_digest"],
                "variant": port["variant"],
                "port_digest": body["port_digest"], "port_id": port["port_id"],
                "resource_revision": port["revision"], "profile_revision": body["profile_revision"],
                "image_sha256": image["sha256"], "image_bytes": image["bytes"],
                "block_bytes": BLOCK, "verity_root_hash": body["verity"]["root_hash"],
                "target": target, "engine": dict(port["engine"]),
            },
            "configuration": {"strategy": config["strategy"],
                              "reference_link_bps": REFERENCE_LINK_BPS,
                              "preload_bytes": config["preload_bytes"],
                              "signed_background_bytes_s": config["background_bytes_s"],
                              "effective_background_cap_bytes_s": adaptive.background_cap(config),
                              "adaptive": config["adaptive"]},
            "hardware": hardware(), "network_hint": network_hint(),
            "role": "MASTER",
            "coverage": {"scheduler_reads": True, "foreground_reads": False,
                         "cache_hits_misses": False, "remote_transfer_bytes": False,
                         "foreground_waits": False, "game_exit_proof": False},
            "initial_full_vfs_hint": warm,
            "measurements": {"foreground_reads": None, "cache_hit_count": None,
                             "cache_miss_count": None, "remote_transfer_bytes": None,
                             "foreground_wait_ns": None},
            "events": [], "dropped_events": 0, "outcome": None,
        }

    def event(self, kind, **fields):
        try:
            events = self.report["events"]
            if len(events) >= self.limit:
                self.report["dropped_events"] += 1
                return
            events.append(dict(seq=len(events), t_ns=max(0, self.clock()-self.origin),
                               kind=kind, **fields))
        except Exception:
            self.failed = True

    def change(self, kind, **fields):
        try:
            if self.last.get(kind) != fields:
                self.last[kind] = fields
                self.event(kind, **fields)
        except Exception:
            self.failed = True

    def reader(self, read, source):
        def measured(offset, length):
            start = None
            try:
                start = self.clock()
            except Exception:
                self.failed = True
            count = None
            try:
                data = read(offset, length)
                count = len(data)
                return data
            finally:
                try:
                    self.event("scheduler_read", source=source, offset_bytes=offset,
                               requested_bytes=length, returned_bytes=count,
                               duration_ns=None if start is None else max(0, self.clock()-start),
                               result="OK" if count == length else "FAILED")
                except Exception:
                    self.failed = True
        return measured

    def finish(self, root, outcome):
        """One private atomic local snapshot; loss is never a gameplay fault."""
        try:
            self.report["outcome"] = outcome
            self.report["instrumentation_error"] = self.failed
            self.report["duration_ns"] = max(0, self.clock()-self.origin)
            self.report["network_end_hint"] = network_hint()
            data = native.canonical(self.report)
            if len(data) > MAX_BYTES:
                return False
            _private_dir(root)
            _replace_private(str(root/REPORT), data)
            return True
        except Exception:
            return False


def start(owner, state, body, port, target, warm):
    """Separate operator opt-in, bound to boot and authenticated descriptor."""
    try:
        from . import quiesce as q
        _private_dir(owner.root)
        if q.read_state(owner.root, ENABLE) != {
            "boot": state["boot"], "descriptor_sha256": state["squashfs_digest"]
        }:
            return None
        return Recorder(state, body, port, target, warm=warm)
    except Exception:
        return None
