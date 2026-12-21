"""One private, cross-process append/rotation path for Kodi and the backend."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import xml.etree.ElementTree as ET

from . import log_records

MAX_BYTES = 512 * 1024


@contextmanager
def guard(path):
    path = Path(path)
    fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise OSError("Unsafe log lock")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def size(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return 0
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise OSError("Unsafe log file")
    return info.st_size


def rotate_locked(path):
    if size(path):
        os.replace(path, str(path) + ".1")


def append(path, line, *, limit=MAX_BYTES):
    data = (line + "\n").encode("utf-8")
    with guard(path):
        existing = size(path)
        if existing and existing + len(data) > limit:
            rotate_locked(path)
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY |
                     os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "ab") as target:
            info = os.fstat(target.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise OSError("Unsafe log file")
            target.write(data)


def enabled(profile):
    """Match the addon default; malformed/untrusted settings fail closed."""
    try:
        fd = os.open(Path(profile) / "settings.xml", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_size > 256 * 1024):
                return False
            root = ET.parse(stream).getroot()
        settings = [node for node in root.iter("setting") if node.get("id") == "activar_log"]
        if not settings:
            return True
        if len(settings) != 1:
            return False
        return (settings[0].get("value") or settings[0].text or "").strip().lower() == "true"
    except FileNotFoundError:
        return True
    except (OSError, ValueError, ET.ParseError):
        return False


class BackendLog:
    def __init__(self, profile, emit=lambda line: print(line, flush=True)):
        self.profile = Path(profile)
        self.emit = emit
        self.states = {}

    def __call__(self, message, level="INFO", *, module="CLOUD"):
        event = log_records.record("Backend · " + message, level, module)
        self.emit(event.line())
        if event.level != "DEBUG" and enabled(self.profile):
            try:
                append(self.profile / "service.log", event.line())
            except OSError:
                # The journal remains available; logging cannot stop maintenance.
                pass

    def state(self, key, message, level="INFO", *, module="CLOUD"):
        value = (message, level, module)
        if self.states.get(key) != value:
            self.states[key] = value
            self(message, level, module=module)
