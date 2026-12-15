"""LAB gaming-range/1 admission and verification over a read-only mount."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from threading import RLock

from .gaming_cache import DISC_PLAYLIST
from .gaming_discs import MAX_DESCRIPTOR_BYTES, disc_dependencies, verify_descriptor
from .gaming_inventory import RemoteProof
from .gaming_resources import IDENTIFIER, Resource, SHA256


VERSION = "gaming-range/1"
BLOCKED = "CLOUD_RESOURCE_UNVERIFIED"
MIN_CHUNK = 64 * 1024
MAX_CHUNK = 4 * 1024 * 1024
MAX_READ = MAX_CHUNK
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


class RangeReader:
    """A descriptor is pinned for the session. No bytes escape before verification."""
    def __init__(self, fd, resource, integrity):
        self.fd, self.resource, self.integrity = fd, resource, integrity

    def pread(self, offset, count):
        if (type(offset) is not int or type(count) is not int or offset < 0 or not 0 <= count <= MAX_READ):
            raise ValueError(BLOCKED)
        end = min(offset + count, self.resource.size)
        if offset >= end:
            return b""
        width = self.integrity.chunk_bytes
        verified = bytearray()
        for index in range(offset // width, (end - 1) // width + 1):
            start = index * width
            length = min(width, self.resource.size - start)
            data = bytearray()
            while len(data) < length:
                piece = os.pread(self.fd, length - len(data), start + len(data))
                if not piece:
                    break
                data.extend(piece)
            if len(data) != length or hashlib.sha256(data).hexdigest() != self.integrity.digests[index]:
                raise ValueError(BLOCKED)
            verified.extend(data[max(0, offset - start):min(length, end - start)])
        return bytes(verified)

    def close(self):
        os.close(self.fd)


class RangeSessions:
    """In-process extension for the existing Cloud owner; no network endpoint."""
    def __init__(self, mount, *, read_only_mount, has_reserve, max_resources):
        self.mount, self.read_only_mount, self.has_reserve = Path(mount), read_only_mount, has_reserve
        if type(max_resources) is not int or max_resources <= 0:
            raise ValueError(BLOCKED)
        self.max_resources = max_resources
        self.session = None
        self.readers = {}
        self.entrypoint = None
        self.playlist = None
        self.lock = RLock()

    def admit(self, catalog, *, boot, session, generation, system, game_id):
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
        selected = {item: range_descriptor(resources[item]) for item in required}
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
                for item, (resource, integrity) in selected.items():
                    fd = open_resource(self.mount, resource)
                    self.readers[item] = RangeReader(fd, resource, integrity)
                for path, sidecars in descriptions.items():
                    data = self.readers[by_path[path]].pread(0, MAX_DESCRIPTOR_BYTES + 1)
                    verify_descriptor(path, sidecars, data)
            except BaseException:
                self._close()
                raise
            self.session = (boot, session, generation)
            self.entrypoint = primary
            self.playlist = "".join(f"./{path}\n" for path in discs).encode() if discs else None
        return required

    def layout(self, *, boot, session, generation):
        with self.lock:
            if self.session != (boot, session, generation):
                raise ValueError(BLOCKED)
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
