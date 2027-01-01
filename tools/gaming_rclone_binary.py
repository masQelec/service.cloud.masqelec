"""Resolve Ubuntu rclone only from administrator-controlled installation paths.

No PATH/environment override. A live mount selects its own verified executable;
pre-mount/local lab commands may select an installed binary in fixed order.
"""
from pathlib import Path
import stat

INSTALLATIONS = (Path("/usr/local/bin/rclone"), Path("/usr/bin/rclone"))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def secure_path(path):
    # Every lexical parent must be an administrator-controlled directory.
    # Resolve symlinks to a canonical target whose parents are also protected.
    path = Path(path)
    require(path.is_absolute(), "RCLONE_EXECUTABLE_UNTRUSTED")
    for parent in path.parents:
        info = parent.stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "RCLONE_EXECUTABLE_UNTRUSTED")
    link = path.lstat()
    require(link.st_uid == 0, "RCLONE_EXECUTABLE_UNTRUSTED")
    real = path.resolve(strict=True)
    require(real.name == "rclone", "RCLONE_EXECUTABLE_UNTRUSTED")
    for parent in real.parents:
        info = parent.stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "RCLONE_EXECUTABLE_UNTRUSTED")
    info = real.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o6022
            and bool(info.st_mode & 0o111), "RCLONE_EXECUTABLE_UNTRUSTED")
    return str(real), identity(info)


def installed():
    """For explicitly unmounted tasks only: prefer the admin local install."""
    for path in INSTALLATIONS:
        try:
            return secure_path(path)[0]
        except FileNotFoundError:
            if path.is_symlink(): raise ValueError("RCLONE_EXECUTABLE_UNTRUSTED") from None
    raise ValueError("RCLONE_EXECUTABLE_MISSING")


def running(proc):
    """Match the actual loaded inode, not argv[0], PATH, or just a basename."""
    exe = proc / "exe"
    observed = exe.resolve(strict=True)
    loaded = identity(exe.stat())
    for path in INSTALLATIONS:
        try:
            # Ignore a different installation, even if it is newer.
            if path.resolve(strict=True) != observed:
                continue
            binary, stamp = secure_path(path)
        except FileNotFoundError:
            continue
        require(Path(binary) == observed and stamp == loaded,
                "RCLONE_EXECUTABLE_CHANGED")
        return binary, stamp
    raise ValueError("MOUNT_EXECUTABLE_UNTRUSTED")
