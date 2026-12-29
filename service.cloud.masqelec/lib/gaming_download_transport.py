"""Bounded read-only rclone child for an explicitly authorized R30-C pilot.

No mount reads, token refresh, config writes, persistent subprocess or disk
payload cache. Each window is completely reaped before bytes can be offered.
"""
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time

from . import gaming_catalog as c, gaming_download_manifest as m, quiesce as q
from . import gaming_slot3_runtime as slot, rclone_token_policy as policy
from .gaming_resources import relative_path

WINDOW = 4 * m.CHUNK
BANDWIDTH = "2M"
DEADLINE = 45
MIN_TOKEN_SECONDS = 180
MANIFEST_PREFIX = "bios/.masqelec-download-v1/"


def restricted_environment(raw, media, *, now=None):
    """Use only the existing Slot3 account, without refresh credentials."""
    slot.fingerprint(raw, media)
    sections = policy.sections(raw)
    token = json.loads(sections[slot.READER]["token"])
    expiry = datetime.fromisoformat(token["expiry"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc) if now is None else now
    if (expiry.tzinfo is None or expiry <= now + timedelta(seconds=MIN_TOKEN_SECONDS)
            or not isinstance(token.get("access_token"), str) or not token["access_token"]
            or token.get("token_type", "").lower() != "bearer"):
        raise ValueError("GAMING_TOKEN_EXPIRING")
    # rclone receives only short-lived access credentials. No refresh token.
    sections[slot.READER]["token"] = json.dumps({
        "access_token": token["access_token"], "token_type": "Bearer", "expiry": token["expiry"]
    }, separators=(",", ":"))
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "HOME": "/tmp"}
    for remote, options in sections.items():
        for key, value in options.items():
            env["RCLONE_CONFIG_" + remote.upper() + "_" + key.upper()] = value
    return env


class Transport:
    """One bounded child; termination is not a pause proof until wait reaps it."""
    def __init__(self, binary, credentials, lease_fd, *, admission, deadline=DEADLINE):
        self.binary = str(binary)
        self.credentials = credentials
        self.lease_fd = lease_fd
        self.admission = admission
        self.deadline = deadline
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.process = None
        self.reading = False
        self.cache = None

    def begin(self):
        # Called under the controller admission lock before publishing flight.
        with self.lock:
            if self.reading or self.process is not None:
                raise BlockingIOError("SOURCE_BUSY")
            self.cancelled.clear()

    def idle(self):
        with self.lock:
            return not self.reading and self.process is None

    def stop(self):
        """Nonblocking cancel, never falsely assert completion."""
        self.cancelled.set()
        with self.lock:
            self.cache = None
            self._kill()

    def _kill(self):
        proc = self.process
        if proc is not None and proc.poll() is None:
            # The exact still-owned child is the process group leader.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def command(self, path, offset, count):
        return [self.binary, "cat", slot.CRYPT + ":" + path,
                "--config", "/dev/null", "--offset", str(offset), "--count", str(count),
                "--bwlimit", BANDWIDTH, "--buffer-size", "0", "--multi-thread-streams", "0",
                "--transfers", "1", "--checkers", "1", "--tpslimit", "2",
                "--contimeout", "8s", "--timeout", "15s", "--retries", "1",
                "--low-level-retries", "1", "--log-level", "ERROR"]

    def _window(self, path, offset, count):
        # Credentials and quiesce admission may involve disk but never FUSE.
        with self.lock:
            if self.reading or self.process is not None or self.cancelled.is_set():
                raise OSError("SOURCE_INTERRUPTED")
            self.reading = True
        proc = None
        try:
            with self.admission():
                try:
                    env = self.credentials()
                    with self.lock:
                        if self.cancelled.is_set():
                            raise OSError("SOURCE_INTERRUPTED")
                        proc = subprocess.Popen(self.command(path, offset, count), env=env,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                stderr=subprocess.DEVNULL, start_new_session=True,
                                                pass_fds=(self.lease_fd, *q.child_options().get("pass_fds", ())))
                        self.process = proc
                    q.child_started(proc)
                    del env
                    deadline = time.monotonic() + self.deadline
                    data = bytearray()
                    with selectors.DefaultSelector() as selector:
                        selector.register(proc.stdout, selectors.EVENT_READ)
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or self.cancelled.is_set():
                                raise OSError("SOURCE_INTERRUPTED_OR_TIMEOUT")
                            if not selector.select(min(remaining, .2)):
                                continue
                            chunk = os.read(proc.stdout.fileno(), min(65536, count + 1 - len(data)))
                            if not chunk:
                                break
                            data.extend(chunk)
                            if len(data) > count:
                                raise ValueError("SOURCE_OVERSIZE")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or proc.wait(timeout=remaining) != 0 or self.cancelled.is_set():
                        raise OSError("SOURCE_UNAVAILABLE")
                    return bytes(data)
                finally:
                    # Hold the quiesce lease until the exact child is reaped.
                    with self.lock:
                        if proc is not None and proc.poll() is None:
                            self._kill()
                    if proc is not None:
                        proc.stdout.close()
                        proc.wait()
                        q.child_finished(proc)
        finally:
            with self.lock:
                if proc is None or proc.poll() is not None:
                    self.process = None
                    self.reading = False

    def read(self, item, offset, count):
        path = relative_path(item["path"])
        if path.startswith(MANIFEST_PREFIX) or path.split("/")[0] not in ("roms", "bios"):
            raise ValueError("UNSUPPORTED_SOURCE")
        if (type(offset) is not int or type(count) is not int or offset < 0
                or offset % m.CHUNK or offset >= item["bytes"]
                or count != min(m.CHUNK, item["bytes"] - offset)):
            raise ValueError("INVALID_RANGE")
        # Cache only fully verified blocks from the same signed file identity.
        key = (path, item["revision"], item["sha256"])
        with self.lock:
            if self.cancelled.is_set():
                raise OSError("SOURCE_INTERRUPTED")
            if self.cache is not None:
                old, start, data = self.cache
                if old == key and start <= offset and offset + count <= start + len(data):
                    return data[offset-start:offset-start+count]
            self.cache = None
        width = min(WINDOW, item["bytes"] - offset)
        data = self._window(path, offset, width)
        if len(data) != width:
            raise OSError("SOURCE_SHORT_READ")
        for index in range(0, width, m.CHUNK):
            expected = item["range_integrity"]["digests"][(offset+index)//m.CHUNK]
            if c.digest(data[index:index+m.CHUNK]) != expected:
                from .gaming_download import Denied
                raise Denied("INTEGRITY_FAILED")
        with self.lock:
            if self.cancelled.is_set():
                raise OSError("SOURCE_INTERRUPTED")
            self.cache = (key, offset, data)
        return data[:count]

    def manifest(self, gid):
        """Explicit private-channel delivery, not a path-taking IPC operation."""
        m.require(m.nav.fullmatch(m.GAME_ID, gid), "GAME_UNKNOWN")
        self.begin()
        raw = self._window(MANIFEST_PREFIX + gid + ".json", 0, m.MAX_MANIFEST + 1)
        m.require(0 < len(raw) <= m.MAX_MANIFEST, "MANIFEST_LIMIT")
        return raw
