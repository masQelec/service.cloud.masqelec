"""Persistent, content-addressed Gaming media storage."""
import os
import stat
import tempfile
from pathlib import Path

from . import gaming_catalog as c
from .rclone_two_mount_journal import _sync


def directory(path):
    path = Path(path)
    path.mkdir(mode=0o755, exist_ok=True)

    info = path.lstat()

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o022
    ):
        raise ValueError("Unsafe Gaming media directory")

    if stat.S_IMODE(info.st_mode) != 0o755:
        path.chmod(0o755)
        _sync(path.parent)

    return path


def object_path(root, digest):
    if not isinstance(digest, str) or not c.SHA.fullmatch(digest):
        raise ValueError("Invalid Gaming media digest")

    return Path(root) / ("image-" + digest)


def read(path, descriptor):
    fd = os.open(
        path,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
    )

    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or info.st_size != descriptor["bytes"]
        ):
            raise ValueError("Unsafe Gaming media object")

        return c.check_media(
            stream.read(c.MEDIA_LIMIT + 1),
            descriptor,
        )


def save(root, descriptor, raw):
    c.check_media(raw, descriptor)

    root = directory(root)
    target = object_path(root, descriptor["sha256"])

    fd, name = tempfile.mkstemp(
        prefix=".media-",
        dir=root,
    )

    temporary = Path(name)

    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())

        os.replace(temporary, target)
        _sync(root)

    finally:
        temporary.unlink(missing_ok=True)

    return target


def ensure(root, descriptor, fetch):
    root = directory(root)
    target = object_path(root, descriptor["sha256"])

    try:
        read(target, descriptor)

        if stat.S_IMODE(target.lstat().st_mode) != 0o644:
            target.chmod(0o644)
            _sync(root)

        return target

    except (FileNotFoundError, ValueError):
        pass

    return save(root, descriptor, fetch(descriptor))


def identity(path, descriptor):
    """Observe an immutable object without reading its payload."""
    return _identity(os.stat(path, follow_symlinks=False), descriptor)


def _identity(info, descriptor):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o644
        or info.st_size != descriptor["bytes"]
    ):
        raise ValueError("Untrusted Gaming media object")

    return [
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    ]


def descriptors(data):
    items = {}

    for row in data["games"].values():
        for image in row["images"].values():
            digest = image["sha256"]
            if not isinstance(digest, str) or not c.SHA.fullmatch(digest):
                raise ValueError("Invalid Gaming media digest")
            previous = items.setdefault(digest, image)

            if previous != image:
                raise ValueError("Conflicting Gaming media descriptors")

    return items


def verify_generation(root, data, receipt):
    """Validate identities against the last content-verified receipt."""
    return verify_items(root, descriptors(data), receipt)


def verify_items(root, items, receipt):
    # Descriptor table already derived from the authenticated snapshot.
    if not isinstance(receipt, dict):
        return False

    if receipt.keys() != items.keys():
        return False

    # Resolve the trusted directory once instead of traversing its full path
    # and validating the already-authenticated digest for every object.
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            return False
        for digest, image in items.items():
            try:
                observed = _identity(os.stat("image-" + digest, dir_fd=fd,
                                             follow_symlinks=False), image)
            except (OSError, ValueError):
                return False
            if receipt[digest] != observed:
                return False
        latest = os.stat(root, follow_symlinks=False)
        if (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns) != (
                latest.st_dev, latest.st_ino, latest.st_mtime_ns, latest.st_ctime_ns):
            return False
    except OSError:
        return False
    finally:
        os.close(fd)

    return True


def read_private_document(path, limit):
    """Bounded private document read, independent of OAuth limits."""
    fd = os.open(
        path,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
    )

    def signature(info):
        return (
            info.st_dev, info.st_ino, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns,
        )

    try:
        before = os.fstat(fd)

        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink != 1
            or not 0 < before.st_size <= limit
        ):
            raise ValueError("Untrusted private Gaming document")

        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(limit + 1)

        after = os.fstat(fd)
        latest = Path(path).lstat()

        if (
            len(raw) != before.st_size
            or signature(before) != signature(after)
            or signature(before) != signature(latest)
        ):
            raise ValueError("Gaming document changed during read")

        return raw

    finally:
        os.close(fd)
