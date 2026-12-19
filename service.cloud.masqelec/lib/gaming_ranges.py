"""LAB gaming-range/1 admission and verification over a read-only mount."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from threading import RLock
from time import monotonic_ns, thread_time_ns

from .gaming_cache import DISC_PLAYLIST
from .gaming_discs import MAX_DESCRIPTOR_BYTES, disc_dependencies, verify_descriptor
from .gaming_inventory import RemoteProof
from .gaming_resources import IDENTIFIER, Resource, SHA256


VERSION = "gaming-range/1"
BLOCKED = "CLOUD_RESOURCE_UNVERIFIED"
MIN_CHUNK = 64 * 1024
MAX_CHUNK = 4 * 1024 * 1024
MAX_READ = MAX_CHUNK
PROOF_BYTES = 1024 * 1024
STRATEGIES = frozenset(("REMOTE_READ", "LOCAL_TECHNICAL", "LOCAL_PREPARATION", "FULL_LOCAL_FALLBACK"))


@dataclass(frozen=True)
class RangeIntegrity:
    chunk_bytes: int
    digests: tuple[str, ...]

    @classmethod
    def parse(cls, resource, obj):
        if not isinstance(obj, dict) or set(obj) != {"chunk_bytes", "digests"}:
            raise ValueError(BLOCKED)
        width, digests = obj["chunk_bytes"], obj["digests"]
        if (type(width) is not int or not MIN_CHUNK <= width <= MAX_CHUNK or width & (width - 1)
                or not isinstance(digests, list) or len(digests) != (resource.size + width - 1) // width
                or not all(isinstance(item, str) and SHA256.fullmatch(item) for item in digests)):
            raise ValueError(BLOCKED)
        return cls(width, tuple(digests))


def build_integrity(stream, expected, proof, *, chunk_bytes=256 * 1024):
    """Publish blocks only after a separately accredited remote content proof."""
    if (not isinstance(expected, Resource) or proof != RemoteProof("present", expected.size, expected.sha256)
            or type(chunk_bytes) is not int or not MIN_CHUNK <= chunk_bytes <= MAX_CHUNK
            or chunk_bytes & (chunk_bytes - 1)):
        raise ValueError(BLOCKED)
    whole = hashlib.sha256()
    digests = []
    remaining = expected.size
    while remaining:
        length = min(chunk_bytes, remaining)
        data = stream.read(length)
        if len(data) != length:
            raise ValueError(BLOCKED)
        whole.update(data)
        digests.append(hashlib.sha256(data).hexdigest())
        remaining -= length
    if stream.read(1) or whole.hexdigest() != expected.sha256:
        raise ValueError(BLOCKED)
    return {"chunk_bytes": chunk_bytes, "digests": digests}


def evidence_state(inventory_size, local=None, remote=None, *, excluded=False):
    """Classify without extrapolating an old or same-size digest to the remote."""
    if excluded:
        return "EXCLUDED"
    if local is None:
        if (isinstance(remote, RemoteProof) and remote.state == "present" and remote.size == inventory_size
                and isinstance(remote.sha256, str) and SHA256.fullmatch(remote.sha256)):
            return "REMOTE_CORRESPONDENCE"
        return "INVENTORIED"
    if not isinstance(local, Resource) or local.size != inventory_size:
        return "PENDING"
    if remote is None:
        return "LOCAL_HASH"
    if remote == RemoteProof("present", local.size, local.sha256):
        return "VERIFIED"
    return "PENDING"


def range_descriptor(descriptor):
    if descriptor.get("strategy") != "REMOTE_READ" or descriptor.get("kind") not in {
        "rom", "disc", "disc_file", "port_data"
    }:
        raise ValueError(BLOCKED)
    resource = Resource(descriptor["path"], descriptor["bytes"], descriptor["sha256"])
    return resource, RangeIntegrity.parse(resource, descriptor.get("range_integrity"))


def open_resource(mount, resource):
    parts = resource.path.split("/")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(mount, flags)
    try:
        device = os.fstat(directory).st_dev
        for component in parts[:-1]:
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
            if os.fstat(directory).st_dev != device:
                raise ValueError(BLOCKED)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            entry = os.fstat(fd)
            if entry.st_dev != device or not stat.S_ISREG(entry.st_mode) or entry.st_size != resource.size:
                raise ValueError(BLOCKED)
        except (OSError, ValueError):
            os.close(fd)
            raise
        return fd
    finally:
        os.close(directory)


@dataclass
class RangeWork:
    requests: int = 0
    bytes_returned: int = 0
    block_checks: int = 0
    block_bytes: int = 0
    pread_calls: int = 0
    pread_elapsed_ns: int = 0
    sha_cpu_ns: int = 0
    sha_checks: int = 0
    proof_matches: int = 0
    worker_cpu_ns: int = 0


class BlockProofs:
    """Bounded immutable proofs, shared only by the readers of one session."""
    def __init__(self):
        self.items = OrderedDict()
        self.bytes = 0

    def authenticate(self, current, expected, work):
        # The current full block was reread. Use bytearray/bytes equality
        # rather than memoryview equality, which compares element by element.
        if expected in self.items:
            if current != self.items[expected]:
                return False
            self.items.move_to_end(expected)
            if work is not None:
                work.proof_matches += 1
            return True

        start = thread_time_ns() if work is not None else 0
        valid = hashlib.sha256(current).hexdigest() == expected
        if work is not None:
            work.sha_checks += 1
            work.sha_cpu_ns += thread_time_ns() - start
        if valid and len(current) <= PROOF_BYTES:
            while self.bytes + len(current) > PROOF_BYTES:
                _, oldest = self.items.popitem(last=False)
                self.bytes -= len(oldest)
            self.items[expected] = bytes(current)
            self.bytes += len(current)
        return valid


class RangeReader:
    """A descriptor is pinned for the session. No bytes escape before verification."""
    def __init__(self, fd, resource, integrity, *, work=None, proofs=None):
        self.fd, self.resource, self.integrity = fd, resource, integrity
        self.work, self.proofs = work, proofs

    def pread(self, offset, count):
        if (type(offset) is not int or type(count) is not int or offset < 0 or not 0 <= count <= MAX_READ):
            raise ValueError(BLOCKED)
        end = min(offset + count, self.resource.size)
        if offset >= end:
            return b""
        width = self.integrity.chunk_bytes
        work = self.work
        started = thread_time_ns() if work is not None else 0
        # Request-scoped scratch. The previous request never authorizes
        # bytes from this one, even when both refer to the same inode.
        first, last = offset // width, (end - 1) // width
        scratch = memoryview(bytearray(min(width, self.resource.size - first * width)))
        verified = bytearray(end - offset) if first != last else None
        for index in range(first, last + 1):
            start = index * width
            length = min(width, self.resource.size - start)
            read = 0
            before = monotonic_ns() if work is not None else 0
            calls = 0
            while read < length:
                size = os.preadv(self.fd, [scratch[read:length]], start + read)
                calls += 1
                if size == 0:
                    break
                read += size
            if work is not None:
                work.pread_calls += calls
                work.pread_elapsed_ns += monotonic_ns() - before
            if work is not None:
                work.block_checks += 1
                work.block_bytes += read
            if read != length:
                raise ValueError(BLOCKED)
            expected = self.integrity.digests[index]
            if self.proofs is None:
                start_sha = thread_time_ns() if work is not None else 0
                valid = hashlib.sha256(scratch[:length]).hexdigest() == expected
                if work is not None:
                    work.sha_checks += 1
                    work.sha_cpu_ns += thread_time_ns() - start_sha
            else:
                current = scratch.obj if length == len(scratch) else bytes(scratch[:length])
                valid = self.proofs.authenticate(current, expected, work)
            if not valid:
                raise ValueError(BLOCKED)
            left, right = max(offset, start), min(end, start + length)
            span = scratch[left - start:right - start]
            if verified is None:
                result = bytes(span)
            else:
                verified[left - offset:right - offset] = span
        if verified is not None:
            result = bytes(verified)
        if work is not None:
            work.requests += 1
            work.bytes_returned += len(result)
            work.worker_cpu_ns += thread_time_ns() - started
        return result

    def close(self):
        os.close(self.fd)


class ImmutableReader:
    """Local content-addressed regular object inside the privileged cache."""
    def __init__(self, path, resource):
        self.resource = resource
        self.fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            self.identity = self._identity()
            with os.fdopen(os.dup(self.fd), "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != resource.sha256:
                    raise ValueError(BLOCKED)
            if self._identity() != self.identity:
                raise ValueError(BLOCKED)
        except BaseException:
            self.close()
            raise

    def _identity(self):
        info = os.fstat(self.fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o444) or info.st_size != self.resource.size):
            raise ValueError(BLOCKED)
        return info.st_ctime_ns, info.st_mtime_ns

    def pread(self, offset, count):
        if not 0 <= offset or not 0 <= count <= MAX_READ or self._identity() != self.identity:
            raise ValueError(BLOCKED)
        data = os.pread(self.fd, count, offset)
        expected = max(0, min(count, self.resource.size - offset))
        if len(data) != expected or self._identity() != self.identity:
            raise ValueError(BLOCKED)
        return data

    def close(self):
        os.close(self.fd)


class RangeSessions:
    """In-process extension for the existing Cloud owner; no network endpoint."""
    def __init__(self, mount, *, read_only_mount, has_reserve, max_resources, work=None):
        self.mount, self.read_only_mount, self.has_reserve = Path(mount), read_only_mount, has_reserve
        if type(max_resources) is not int or max_resources <= 0:
            raise ValueError(BLOCKED)
        self.max_resources = max_resources
        self.work = work
        self.session = None
        self.readers = {}
        self.entrypoint = None
        self.playlist = None
        self.lock = RLock()

    def admit(self, catalog, *, boot, session, generation, system, game_id, resource_ids=None,
              local_objects=None):
        from .gaming_verifier import launch_resource_ids

        if (not all(isinstance(item, str) and IDENTIFIER.fullmatch(item) for item in (boot, session, system, game_id))
                or not isinstance(generation, str) or not SHA256.fullmatch(generation)):
            raise ValueError(BLOCKED)
        launch, resources = catalog.verified_selection(system, game_id, expected_generation=generation)
        if "port_script" in launch:
            raise ValueError(BLOCKED)
        required = launch_resource_ids(launch)
        if not 0 < len(required) <= self.max_resources:
            raise ValueError(BLOCKED)
        # Explicit v1 bridge: verify the exact signed closure before opening
        # any FUSE resource. The older in-process lab entry remains unchanged.
        if resource_ids is not None and (
                not isinstance(resource_ids, (list, tuple))
                or len(resource_ids) != len(required)
                or not all(isinstance(item, str) and IDENTIFIER.fullmatch(item) for item in resource_ids)
                or set(resource_ids) != set(required)):
            raise ValueError(BLOCKED)
        local_objects = local_objects or {}
        if not local_objects.keys() <= set(required):
            raise ValueError(BLOCKED)
        selected = {}
        for item in required:
            descriptor = resources[item]
            if item in local_objects and descriptor.get("strategy") in (
                    "LOCAL_TECHNICAL", "LOCAL_PREPARATION", "FULL_LOCAL_FALLBACK"):
                selected[item] = Resource(descriptor["path"], descriptor["bytes"], descriptor["sha256"]), None
            else:
                selected[item] = range_descriptor(descriptor)
        by_path = {resource.path: item for item, (resource, _) in selected.items()}
        if len(by_path) != len(selected):
            raise ValueError(BLOCKED)
        descriptions = disc_dependencies(launch, resources)
        discs = tuple(resources[item]["path"] for item in launch.get("discs", ()))
        if any(Path(path).suffix.lower() not in {".cue", ".gdi", ".chd", ".iso", ".pbp"} for path in discs):
            raise ValueError(BLOCKED)
        primary = DISC_PLAYLIST if discs else resources[launch["primary"]]["path"]
        if not discs and Path(primary).suffix.lower() == ".m3u":
            raise ValueError(BLOCKED)
        with self.lock:
            if self.session is not None or not self.read_only_mount(self.mount) or not self.has_reserve():
                raise ValueError(BLOCKED)
            try:
                proofs = BlockProofs()
                for item, (resource, integrity) in selected.items():
                    if integrity is None:
                        self.readers[item] = ImmutableReader(local_objects[item], resource)
                        continue
                    fd = open_resource(self.mount, resource)
                    # A proof budget must never be able to hold a full resource.
                    reuse = proofs if resource.size > PROOF_BYTES else None
                    self.readers[item] = RangeReader(fd, resource, integrity, work=self.work, proofs=reuse)
                for path, sidecars in descriptions.items():
                    data = self.readers[by_path[path]].pread(0, MAX_DESCRIPTOR_BYTES + 1)
                    verify_descriptor(path, sidecars, data)
                if resource_ids is not None:
                    # An opened inode and matching size are not content proof.
                    # Authenticate one initial block per remaining resource;
                    # every later read still authenticates all consumed blocks.
                    for item, reader in self.readers.items():
                        if reader.resource.path not in descriptions:
                            if len(reader.pread(0, 1)) != 1:
                                raise ValueError(BLOCKED)
            except BaseException:
                self._close()
                raise
            self.session = (boot, session, generation)
            self.entrypoint = primary
            self.playlist = "".join(f"./{path}\n" for path in discs).encode() if discs else None
        return required

    def _require_session(self, boot, session, generation):
        if self.session != (boot, session, generation):
            raise ValueError(BLOCKED)

    def require_session(self, *, boot, session, generation):
        with self.lock:
            self._require_session(boot, session, generation)

    def layout(self, *, boot, session, generation):
        with self.lock:
            self._require_session(boot, session, generation)
            return self.entrypoint, self.playlist, tuple(
                (reader.resource.path, item, reader.resource.size) for item, reader in self.readers.items())

    def read(self, *, boot, session, generation, resource_id, offset, count):
        with self.lock:
            if self.session != (boot, session, generation) or resource_id not in self.readers or not self.has_reserve():
                raise ValueError(BLOCKED)
            return self.readers[resource_id].pread(offset, count)

    def release(self, *, boot, session, generation, consumer_exited):
        with self.lock:
            if self.session != (boot, session, generation) or consumer_exited is not True:
                return False
            self._close()
            return True

    def _close(self):
        for reader in self.readers.values():
            reader.close()
        self.readers.clear()
        self.session = self.entrypoint = self.playlist = None
