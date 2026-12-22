"""Detect replacement of the installed Cloud backend source."""

import hashlib
import os
import stat

from pathlib import Path


ADDON = Path("/storage/.kodi/addons/service.cloud.masqelec")


def fingerprint(root=ADDON):
    root = Path(root)

    before = root.lstat()

    if not stat.S_ISDIR(before.st_mode):
        raise ValueError("Invalid backend source directory")

    digest = hashlib.sha256()

    files = [root / "addon.xml"]
    files.extend(sorted((root / "lib").rglob("*.py")))

    if len(files) < 2:
        raise ValueError("Incomplete backend source")

    for path in files:
        fd = os.open(
            path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
        )

        with os.fdopen(fd, "rb") as stream:
            first = os.fstat(stream.fileno())

            if (
                not stat.S_ISREG(first.st_mode)
                or first.st_uid != before.st_uid
                or first.st_mode & 0o022
            ):
                raise ValueError("Unsafe backend source file")

            relative = path.relative_to(root).as_posix()

            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")

            file_digest = hashlib.sha256()

            while True:
                block = stream.read(65536)

                if not block:
                    break

                file_digest.update(block)

            last = os.fstat(stream.fileno())
            current = path.lstat()

            def identity(info):
                return (
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                )

            if not (
                identity(first)
                == identity(last)
                == identity(current)
            ):
                raise ValueError("Backend source changed")

            digest.update(file_digest.digest())

    after = root.lstat()

    if (
        before.st_dev != after.st_dev
        or before.st_ino != after.st_ino
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise ValueError("Backend directory replaced")

    return digest.hexdigest()


class Revision:

    def __init__(self, root=ADDON):
        self.root = Path(root)
        self.running = fingerprint(self.root)
        self.candidate = None

    def changed(self):
        try:
            current = fingerprint(self.root)
        except (OSError, ValueError):
            self.candidate = None
            return False

        if current == self.running:
            self.candidate = None
            return False

        # Require two consecutive complete observations.
        stable = current == self.candidate

        self.candidate = current

        return stable
