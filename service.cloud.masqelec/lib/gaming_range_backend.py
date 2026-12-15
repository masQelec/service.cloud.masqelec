"""Candidate Gaming-only VFS profile and C05-B owner adapter. LAB wiring only."""
from dataclasses import dataclass
from functools import partial
import os
from pathlib import Path
import re

from . import backend_owner, cloud_daemon, gaming, quiesce
from .gaming_ranges import BLOCKED, MAX_CHUNK, VERSION


@dataclass(frozen=True)
class CacheProfile:
    cache: Path
    soft_bytes: int
    reserve: int
    chunk_bytes: int = 128 * 1024
    buffer_bytes: int = 64 * 1024
    ahead_bytes: int = 64 * 1024
    chunk_limit_bytes: int | None = None
    handle_cache_seconds: int | None = None

    def __post_init__(self):
        if (not self.cache.is_absolute() or any(type(value) is not int or value <= 0 for value in (
                self.soft_bytes, self.reserve, self.chunk_bytes, self.buffer_bytes))
                or type(self.ahead_bytes) is not int or self.ahead_bytes < 0
                or self.chunk_bytes > self.soft_bytes
                or (self.chunk_limit_bytes is not None and (type(self.chunk_limit_bytes) is not int
                    or not self.chunk_bytes <= self.chunk_limit_bytes <= self.soft_bytes))
                or (self.handle_cache_seconds is not None and (type(self.handle_cache_seconds) is not int
                    or self.handle_cache_seconds < 0))):
            raise ValueError("Invalid Gaming cache profile")

    def available(self):
        result = os.statvfs(self.cache)
        return result.f_bavail * result.f_frsize >= self.reserve + MAX_CHUNK + self.buffer_bytes + self.ahead_bytes

    def command(self, executable, mount, config):
        """Use a dedicated candidate and a caller-owned reader profile and cache."""
        locations = tuple(Path(item) for item in (executable, mount, config, self.cache))
        if any(not path.is_absolute() for path in locations):
            raise ValueError("Gaming requires isolated candidate paths")
        binary, target, settings, cache = (path.resolve() for path in locations)
        if (len({binary, target, settings, cache}) != 4 or binary == Path("/usr/bin/rclone").resolve()
                or any(path.is_relative_to(target) or path.is_relative_to(cache) for path in (binary, settings))
                or target.is_relative_to(cache) or cache.is_relative_to(target)):
            raise ValueError("Gaming requires isolated candidate paths")
        command = [str(executable), "mount", "gaming_crypt:", str(mount), "--config", str(config),
                "--read-only", "--vfs-cache-mode", "full", "--cache-dir", str(self.cache),
                "--default-permissions", "--file-perms", "0440", "--dir-perms", "0550",
                "--log-level", "ERROR", "--vfs-cache-max-size", str(self.soft_bytes),
                "--vfs-cache-min-free-space", str(self.reserve), "--buffer-size", str(self.buffer_bytes),
                "--vfs-read-ahead", str(self.ahead_bytes), "--vfs-read-chunk-size", str(self.chunk_bytes),
                "--vfs-read-chunk-size-limit", str(self.chunk_limit_bytes or self.chunk_bytes),
                "--vfs-read-chunk-streams", "0", "--poll-interval", "0"]
        if self.handle_cache_seconds is not None:
            command.extend(("--vfs-handle-caching", f"{self.handle_cache_seconds}s"))
        return command


def read_only_gaming(mount, table=None):
    if table is None:
        table = Path("/proc/self/mountinfo").read_text()
    expected = os.fspath(mount)
    entries = []
    for row in table.splitlines():
        front, _, back = row.partition(" - ")
        fields = front.split()
        if len(fields) >= 6 and fields[4] == expected:
            entries.append((fields, back.split()))
    if len(entries) != 1:
        return False
    fields, backend = entries[0]
    return (len(backend) >= 2 and fields[3] == "/" and "ro" in fields[5].split(",")
            and backend[0] == "fuse.rclone"
            and bool(re.fullmatch(r"gaming_crypt(?:\{[A-Za-z0-9_-]+\})?:", backend[1])))


class DaemonRangeAdapter:
    """Attach to the sole C05-B owner, outside scheduler and v1 dispatch."""
    def __init__(self, ranges, *, owner, boot):
        if not isinstance(owner, backend_owner.DaemonLease) or not owner.owned():
            raise ValueError(BLOCKED)
        self.ranges, self.owner, self.boot = ranges, owner, boot

    def _mode(self):
        return cloud_daemon.operating_mode(self.owner.root, self.boot)

    def prepare(self, version, catalog, **selection):
        if (version != VERSION or not self.owner.owned() or selection.get("boot") != self.boot
                or self._mode() != "NORMAL"):
            raise ValueError(BLOCKED)
        return self.ranges.admit(catalog, **selection)

    def prepare_v1(self, version, catalog, *, boot, session, generation, system,
                   game_id, resource_ids):
        """LAB bridge candidate; prepare pinned resources, never emit v1 READY.

        Called by the current owner thread before the v1 drain. The caller
        still needs the transactional session handoff and bounded I/O
        supervisor before this can be exposed by the device runtime.
        """
        self._check_session_owner(version, boot)
        gaming.validate({"version": 1, "operation": "prepare_gaming",
                         "boot_id": boot, "session_id": session,
                         "source": "CLOUD", "resources": resource_ids})
        with quiesce.operation(self.owner.root, worker="gaming_remote_prepare", fresh=True):
            required = self.prepare(version, catalog, boot=boot, session=session,
                                    generation=generation, system=system,
                                    game_id=game_id, resource_ids=resource_ids)
            # If a concurrent prepare has begun draining, no remote consumer
            # has been launched: close only our candidate range lease.
            try:
                if self._mode() != "NORMAL":
                    raise ValueError(BLOCKED)
            except BaseException:
                self.ranges.release(boot=boot, session=session, generation=generation,
                                    consumer_exited=True)
                raise
            return required

    def _check_session_owner(self, version, boot):
        if version != VERSION or not self.owner.owned() or boot != self.boot:
            raise ValueError(BLOCKED)

    def authorized_read(self, version, **request):
        # The owner authorizes on its own thread. The range lease validates
        # identity again when a worker reaches the pinned descriptors.
        self._check_session_owner(version, request.get("boot"))
        return partial(self.ranges.read, **request)

    def finish_read(self, version, *, boot, session, generation):
        self._check_session_owner(version, boot)
        self.ranges.require_session(boot=boot, session=session, generation=generation)

    def read(self, version, **request):
        return self.authorized_read(version, **request)()

    def layout(self, version, **request):
        if version != VERSION or not self.owner.owned() or request.get("boot") != self.boot:
            raise ValueError(BLOCKED)
        return self.ranges.layout(**request)

    def release(self, version, **request):
        if version != VERSION or not self.owner.owned() or request.get("boot") != self.boot:
            return False
        return self.ranges.release(**request)
