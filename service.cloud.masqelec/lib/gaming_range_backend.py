"""Candidate Gaming-only VFS profile and C05-B owner adapter. LAB wiring only."""
from dataclasses import dataclass
from functools import partial
import fcntl
import os
from pathlib import Path
import re
import time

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
        self._v1_prepared = None
        self._v1_reserved = False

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
            self._v1_prepared = (catalog, (boot, session, generation), tuple(resource_ids))
            return required

    def reserve_v1(self, version, *, boot, session, generation):
        """Reserve the real v1 drain in an isolated lab; never authorize READY.

        Only the live owner holding the exact in-memory prepared descriptors
        may reserve. The durable session blocks other work if this owner dies.
        No FUSE, network or blocking range operation under admission.
        """
        self._check_session_owner(version, boot)
        root = self.owner.root
        if root.resolve() == quiesce.ROOT.resolve() or any(
                p == Path("/storage") or Path("/storage") in p.parents
                for p in (root.resolve(), self.owner.path.resolve(),
                          self.ranges.mount.resolve())):
            raise ValueError("Remote reservation is restricted to laboratory paths")
        identity = (boot, session, generation)
        prepared = self._v1_prepared
        if prepared is None or prepared[1] != identity or self._v1_reserved:
            raise ValueError(BLOCKED)
        catalog, _, resources = prepared
        # The range lock must not wait on a stuck read while admission is held.
        if not self.ranges.lock.acquire(blocking=False):
            raise BlockingIOError(BLOCKED)
        try:
            with quiesce._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
                if (not self.owner.owned()
                        or backend_owner.selected(self.owner.path) != backend_owner.DAEMON
                        or quiesce.closed(root) or not quiesce.drained(root)
                        or quiesce.has_kodi_jobs(root)
                        or quiesce.read_state(root, "retired-" + session) is not None
                        or self.ranges.session != identity
                        or catalog.state()["active"] != generation):
                    raise ValueError(BLOCKED)
                # Reuse the same live Kodi service proof as the v1 controller.
                try:
                    with quiesce.service(root):
                        raise ValueError(BLOCKED)
                except BlockingIOError:
                    pass
                quiesce.write_state(root, gaming.SESSION, {
                    "id": session, "boot_id": boot, "mode": "DRAINING",
                    "source": "CLOUD", "resources": list(resources),
                    "started": time.monotonic(), "generation": generation})
                self._v1_reserved = True
        finally:
            self.ranges.lock.release()
        return "DRAINING"

    def _check_reserved_read(self, boot, session, generation):
        if not self._v1_reserved:
            return
        prepared = self._v1_prepared
        state = quiesce.read_state(self.owner.root, gaming.SESSION)
        if (prepared is None or prepared[1] != (boot, session, generation)
                or not state or state.get("id") != session or state.get("boot_id") != boot
                or state.get("source") != "CLOUD" or state.get("mode") != "DRAINING"
                or state.get("generation") != generation
                or state.get("resources") != list(prepared[2])
                or quiesce.read_state(self.owner.root, "retired-" + session) is not None):
            raise ValueError(BLOCKED)

    def _check_session_owner(self, version, boot):
        if version != VERSION or not self.owner.owned() or boot != self.boot:
            raise ValueError(BLOCKED)

    def authorized_read(self, version, **request):
        # The owner authorizes on its own thread. The range lease validates
        # identity again when a worker reaches the pinned descriptors.
        self._check_session_owner(version, request.get("boot"))
        self._check_reserved_read(request.get("boot"), request.get("session"), request.get("generation"))
        return partial(self.ranges.read, **request)

    def finish_read(self, version, *, boot, session, generation):
        self._check_session_owner(version, boot)
        self._check_reserved_read(boot, session, generation)
        self.ranges.require_session(boot=boot, session=session, generation=generation)

    def read(self, version, **request):
        data = self.authorized_read(version, **request)()
        if self._v1_reserved:
            self.finish_read(version, boot=request["boot"], session=request["session"],
                             generation=request["generation"])
        return data

    def layout(self, version, **request):
        if version != VERSION or not self.owner.owned() or request.get("boot") != self.boot:
            raise ValueError(BLOCKED)
        self._check_reserved_read(request.get("boot"), request.get("session"), request.get("generation"))
        return self.ranges.layout(**request)

    def release(self, version, **request):
        if version != VERSION or not self.owner.owned() or request.get("boot") != self.boot:
            return False
        if self._v1_reserved:
            prepared = self._v1_prepared
            identity = (request.get("boot"), request.get("session"), request.get("generation"))
            if prepared is None or prepared[1] != identity or request.get("consumer_exited") is not True:
                return False
            root = self.owner.root
            state = quiesce.read_state(root, gaming.SESSION)
            retired = quiesce.read_state(root, "retired-" + identity[1])
            # No CLOUD game can be launched by this lab reservation. Require
            # actual v1 cancellation and absence of our active session.
            if (retired != {"result": "CANCELLED"} or state is None
                    or (state.get("id") == identity[1] and state.get("mode") != "NORMAL")):
                return False
        released = self.ranges.release(**request)
        if released:
            self._v1_reserved = False
            self._v1_prepared = None
        return released


class MixedRangeAdapter:
    """Use a per-game lease during GAMING without changing the v1 adapter."""
    def __init__(self, ranges, identity, permit):
        self.ranges, self.identity, self.permit = ranges, dict(identity), permit

    def _authorize(self, version, request):
        if (version != VERSION or any(request.get(key) != value
                                     for key, value in self.identity.items()) or not self.permit()):
            raise ValueError(BLOCKED)

    def layout(self, version, **identity):
        self._authorize(version, identity)
        return self.ranges.layout(**identity)

    def check_metadata(self):
        # The layout already pins the range session. Do not wait on its
        # payload lock from the FUSE event loop; enforce the live journal.
        self._authorize(VERSION, self.identity)

    def authorized_read(self, version, **request):
        self._authorize(version, request)
        return partial(self.ranges.read, **request)

    def finish_read(self, version, **identity):
        self._authorize(version, identity)
        self.ranges.require_session(**identity)
