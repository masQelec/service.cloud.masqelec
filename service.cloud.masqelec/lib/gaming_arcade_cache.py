"""Private, demand-only arcade ZIP cache. The mixed-work fence owns all writes."""
import errno
import hashlib
import os
from pathlib import Path
import shutil
import stat
from tempfile import NamedTemporaryFile

from . import gaming_catalog as c, gaming_direct_policy as policy
from .gaming_media_store import read_private_document
from .rclone_two_mount_journal import _private_dir, _replace_private, _sync

CAPABILITY = "arcade-cache/1"
EXTENSIONS = [policy.CAPABILITY, CAPABILITY]
PIN_MODE = CAPABILITY
DIRECTORY = "gaming-arcade-cache-v1"
LEASE_PREFIX = "arcade-lease-"
BLOCK = 1024 * 1024
PREPARE_TIMEOUT = 900
STALL_TIMEOUT = 120
POLL_MS = 1000
PREPARED_SECONDS = 120
OFFER_LIMIT = 65536
METADATA_LIMIT = 16384
LOCAL_FS = {"ext2", "ext3", "ext4", "f2fs", "btrfs", "xfs", "overlay", "zfs"}


class CacheError(ValueError):
    pass


class DamagedObject(CacheError):
    def __init__(self, identity):
        super().__init__("CACHE_INTEGRITY_FAILED")
        self.identity = identity


def selected(entry):
    if not entry or entry["system"] not in policy.ARCADE or policy.suffix(entry["files"][0]["path"]) != "zip":
        return []
    return [item for item in entry["files"] if item["kind"] in {"primary", "parent", "arcade_bios"}
            and policy.suffix(item["path"]) == "zip"]


def cache_digest(state, backing):
    return c.digest(c.encode([state["boot"], state["session"], state["reservation"],
                              state["content_digest"], backing]))


def stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns]


def mount_id(fd):
    with open("/proc/self/fdinfo/" + str(fd), encoding="ascii") as stream:
        for line in stream:
            if line.startswith("mnt_id:"):
                value = line.split()[1]
                if value.isdecimal():
                    return value
    raise CacheError("CACHE_INTEGRITY_FAILED")


def safe_directory(path, *, private=True, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if private:
        _private_dir(path)
    else:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise CacheError("CACHE_INTEGRITY_FAILED")


def directory_mount(path):
    fd = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        return mount_id(fd), os.fstat(fd).st_dev
    finally:
        os.close(fd)


def local_mount(mid):
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        for line in stream:
            left, sep, right = line.partition(" - ")
            if sep and left.split()[0] == mid:
                return right.split()[0] in LOCAL_FS
    return False


def regular(path, *, mode=None):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or (mode is not None and stat.S_IMODE(info.st_mode) != mode)):
        raise CacheError("CACHE_INTEGRITY_FAILED")
    return info


class Cache:
    """No session directories or mounts on disk. Only bytes and private revision references."""
    def __init__(self, profile, *, reserve=None):
        self.profile = Path(profile)
        self.root = self.profile / DIRECTORY
        self.objects, self.refs = self.root / "objects", self.root / "refs"
        self.reserve = reserve
        safe_directory(self.profile, private=False)
        # Reject symlinked ancestors: the consumer uses the same fixed source root.
        if self.profile.resolve() != self.profile:
            raise CacheError("CACHE_INTEGRITY_FAILED")
        self.mount = directory_mount(self.profile)
        if not local_mount(self.mount[0]):
            raise CacheError("CACHE_INTEGRITY_FAILED")
        for path in (self.root, self.objects, self.refs):
            safe_directory(path, create=True)
            if directory_mount(path) != self.mount:
                raise CacheError("CACHE_INTEGRITY_FAILED")

    def association(self, library, item):
        return {"library": library, "path": item["path"], "revision": item["revision"],
                "bytes": item["bytes"]}

    def ref(self, library, item):
        return self.refs / c.digest(c.encode([library, item["path"]]))

    def space(self, needed, protected):
        usage = shutil.disk_usage(self.objects)
        reserve = max(128 * 1024**2, usage.total // 100) if self.reserve is None else self.reserve
        if usage.free - needed >= reserve:
            return
        candidates = []
        for path in self.objects.iterdir():
            if c.SHA.fullmatch(path.name) and path.name not in protected:
                info = regular(path, mode=0o444)
                candidates.append((info.st_atime_ns, path))
        for _, path in sorted(candidates):
            path.unlink()
            if shutil.disk_usage(self.objects).free - needed >= reserve:
                _sync(self.objects)
                return
        if candidates:
            _sync(self.objects)
        raise CacheError("CACHE_ENOSPC")

    def object_info(self, digest, size, *, verify=False, guard=lambda: None, activity=lambda: None):
        if not isinstance(digest, str) or not c.SHA.fullmatch(digest):
            raise CacheError("CACHE_INTEGRITY_FAILED")
        path = self.objects / digest
        before = regular(path, mode=0o444)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if stamp(os.fstat(fd)) != stamp(before) or (mount_id(fd), before.st_dev) != self.mount:
                raise CacheError("CACHE_INTEGRITY_FAILED")
            if before.st_size != size:
                raise DamagedObject(stamp(before))
            if verify:
                h = hashlib.sha256()
                total = 0
                while True:
                    guard()
                    block = os.read(fd, BLOCK)
                    if not block:
                        break
                    total += len(block)
                    if total > size:
                        raise CacheError("CACHE_INTEGRITY_FAILED")
                    h.update(block)
                    activity()
                damaged = total != size or h.hexdigest() != digest
            else:
                damaged = False
            if stamp(os.fstat(fd)) != stamp(before) or stamp(regular(path, mode=0o444)) != stamp(before):
                raise CacheError("CACHE_INTEGRITY_FAILED")
            if damaged:
                raise DamagedObject(stamp(before))
        finally:
            os.close(fd)
        return {"type": "LOCAL_CACHE", "source": str(path), "sha256": digest,
                "mount_id": self.mount[0],
                "identity": {"device": str(before.st_dev), "inode": str(before.st_ino),
                             "mtime_ns": str(before.st_mtime_ns), "ctime_ns": str(before.st_ctime_ns)}}

    def discard_damaged(self, digest, error, protected):
        path = self.objects / digest
        if digest in protected or stamp(regular(path, mode=0o444)) != error.identity:
            raise CacheError("CACHE_INTEGRITY_FAILED")
        path.unlink()
        _sync(self.objects)

    def get(self, library, item, *, guard, phase, activity, fetch, remote_check, protected, prefix):
        """Return verified local backing; a cache hit never reads remote payload."""
        ref = self.ref(library, item)
        association = self.association(library, item)
        phase("CHECKING_CACHE")
        guard()
        try:
            record = c.decode(read_private_document(ref, METADATA_LIMIT))
        except FileNotFoundError:
            record = None
        except (ValueError, KeyError, TypeError) as error:
            raise CacheError("CACHE_INTEGRITY_FAILED") from error
        if record is not None:
            if not isinstance(record, dict) or set(record) != set(association) | {"sha256"}:
                raise CacheError("CACHE_INTEGRITY_FAILED")
            if not isinstance(record["sha256"], str) or not c.SHA.fullmatch(record["sha256"]):
                raise CacheError("CACHE_INTEGRITY_FAILED")
            if {k: record[k] for k in association} == association:
                digest = record["sha256"]
                phase("VERIFYING")
                try:
                    backing = self.object_info(digest, item["bytes"], verify=True, guard=guard, activity=activity)
                except FileNotFoundError:
                    pass  # evicted object; its small reference is not an active pin
                except DamagedObject as error:
                    self.discard_damaged(digest, error, protected)
                else:
                    remote_check()
                    guard()
                    return backing

        self.space(item["bytes"], protected)
        phase("FETCHING")
        total = 0
        h = hashlib.sha256()
        temp = None
        try:
            with NamedTemporaryFile(dir=self.objects, prefix=prefix, delete=False) as out:
                temp = Path(out.name)
                with fetch() as stream:
                    while True:
                        guard()
                        block = stream.read(BLOCK)
                        if not block:
                            break
                        total += len(block)
                        if total > item["bytes"]:
                            raise CacheError("CACHE_INTEGRITY_FAILED")
                        out.write(block)
                        h.update(block)
                        # Reobserve free space as other applications may write
                        # during a large transfer. Never evict protected objects.
                        self.space(item["bytes"] - total, protected)
                        activity(total)
                if total != item["bytes"]:
                    raise CacheError("CACHE_INTEGRITY_FAILED")
                remote_check()
                guard()
                phase("COMMITTING")
                out.flush()
                os.fchmod(out.fileno(), 0o444)
                os.fsync(out.fileno())
            digest = h.hexdigest()
            target = self.objects / digest
            try:
                phase("VERIFYING")
                backing = self.object_info(digest, total, verify=True, guard=guard, activity=activity)
            except (FileNotFoundError, DamagedObject) as error:
                if isinstance(error, DamagedObject):
                    self.discard_damaged(digest, error, protected)
                phase("COMMITTING")
                os.replace(temp, target)
                _sync(self.objects)
                backing = self.object_info(digest, total)
            guard()
            remote_check()
            phase("COMMITTING")
            _replace_private(ref, c.encode({**association, "sha256": digest}))
            return backing
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise CacheError("CACHE_ENOSPC") from error
            raise
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def discard_old_staging(self, current_boot):
        prefixes = set()
        for path in self.objects.iterdir():
            if path.name.startswith(".arcade-"):
                boot, reservation = staging_identity(path, self.mount)
                if boot == current_boot:
                    raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
                prefixes.add(staging_prefix(boot, reservation))
        for prefix in prefixes:
            self.discard_staging(prefix)

    def discard_staging(self, prefix):
        discard_staging(self.objects, self.mount, prefix)


def staging_prefix(boot, reservation):
    return ".arcade-" + boot + "-" + reservation + "-"


def lease_path(root, reservation):
    from .gaming import uuid_text
    if not uuid_text(reservation):
        raise CacheError("CACHE_INTEGRITY_FAILED")
    return root / (LEASE_PREFIX + reservation)


def lease_record(state, backing, sizes):
    return {**{k: state[k] for k in ("boot", "session", "reservation", "generation",
                                      "content_digest", "cache_digest")}, "backing": backing, "sizes": sizes}


def save_lease(root, state, backing, sizes):
    raw = c.encode(lease_record(state, backing, sizes))
    if len(raw) > OFFER_LIMIT:
        raise CacheError("RESPONSE_LIMIT")
    _replace_private(lease_path(root, state["reservation"]), raw)


def load_lease(root, state):
    record = c.decode(read_private_document(lease_path(root, state["reservation"]), OFFER_LIMIT))
    backing, sizes = record["backing"], record["sizes"]
    if (record != lease_record(state, backing, sizes) or not isinstance(backing, list)
            or not isinstance(sizes, dict) or set(sizes) != {item["path"] for item in backing}
            or any(type(size) is not int or size <= 0 for size in sizes.values())
            or cache_digest(state, backing) != state["cache_digest"]):
        raise CacheError("CACHE_INTEGRITY_FAILED")
    return backing, sizes


def release(root, profile, state):
    """Only under mixed-work, after work/consumer exit is proven by the caller."""
    path = lease_path(root, state["reservation"])
    try:
        record = c.decode(read_private_document(path, OFFER_LIMIT))
    except FileNotFoundError:
        pass
    else:
        if any(record.get(k) != state[k] for k in ("boot", "session", "reservation", "generation")):
            raise CacheError("CACHE_INTEGRITY_FAILED")
        if "cache_digest" in state and record != lease_record(state, record["backing"], record["sizes"]):
            raise CacheError("CACHE_INTEGRITY_FAILED")
        path.unlink()
        _sync(root)
    cache_root = Path(profile) / DIRECTORY
    try:
        safe_directory(cache_root)
    except FileNotFoundError:
        return
    objects = cache_root / "objects"
    try:
        safe_directory(objects)
    except FileNotFoundError:
        return
    mount = directory_mount(Path(profile))
    if (not local_mount(mount[0]) or directory_mount(cache_root) != mount
            or directory_mount(objects) != mount):
        raise CacheError("CACHE_INTEGRITY_FAILED")
    discard_staging(objects, mount, staging_prefix(state["boot"], state["reservation"]))


def discard_staging(objects, mount, prefix):
    deleted = False
    for path in objects.iterdir():
        if path.name.startswith(prefix):
            staging_identity(path, mount)
            path.unlink()
            deleted = True
    if deleted:
        _sync(objects)


def staging_identity(path, mount):
    from .gaming import uuid_text
    name = path.name[len(".arcade-"):]
    boot, rid = name[:36], name[37:73]
    if (len(name) <= 74 or name[36] != "-" or name[73] != "-"
            or not uuid_text(boot) or not uuid_text(rid)):
        raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
    info = regular(path)
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
    try:
        if (stamp(os.fstat(fd)) != stamp(info) or (mount_id(fd), info.st_dev) != mount
                or stat.S_IMODE(info.st_mode) not in (0o600, 0o444)):
            raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
    finally:
        os.close(fd)
    return boot, rid


def historical_clear(controller):
    """Read-only proof: old-boot private staging cannot be an offered object.
    It has no digest filename or lease; reclaim on the next fenced preparation."""
    for path in controller.root.iterdir():
        if path.name.startswith(LEASE_PREFIX):
            raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
    base = controller.profile / DIRECTORY
    try:
        safe_directory(base)
    except FileNotFoundError:
        return
    mount = directory_mount(controller.profile)
    if not local_mount(mount[0]) or directory_mount(base) != mount:
        raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
    objects = base / "objects"
    try:
        safe_directory(objects)
    except FileNotFoundError:
        return
    if directory_mount(objects) != mount:
        raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
    for path in objects.iterdir():
        if path.name.startswith(".arcade-"):
            boot, _ = staging_identity(path, mount)
            if boot == controller.boot:
                raise CacheError("TECHNICAL_RESOURCES_UNVERIFIED")
