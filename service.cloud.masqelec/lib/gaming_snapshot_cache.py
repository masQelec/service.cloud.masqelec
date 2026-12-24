"""One authenticated navigation snapshot per native backend.

Native IPC and catalog maintenance share one authenticated snapshot.
Standalone CLI and explicit uncached verification retain the disk path.
Files are atomically replaced by Store.activate. Cached documents must be
treated as read-only by consumers.
"""
from contextlib import contextmanager
import os
import stat
import threading
import time

_scope = threading.local()


@contextmanager
def using(cache):
    old = getattr(_scope, "cache", None)
    _scope.cache = cache
    try:
        yield
    finally:
        _scope.cache = old


def active():
    return getattr(_scope, "cache", None)


def identity(paths):
    result = []
    for path in paths:
        try:
            info = path.lstat()
        except FileNotFoundError:
            result.append(None)
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("Unsafe navigation snapshot file")
        result.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                       info.st_ctime_ns, info.st_mode, info.st_uid))
    return tuple(result)


class SnapshotCache:
    def __init__(self):
        self.lock = threading.Lock()
        self.marker = self.value = None
        self.hits = self.misses = self.load_ns = 0

    def snapshot(self):
        # Advisory counters: never wait for slow signature verification.
        return {"hits": self.hits, "misses": self.misses,
                "load_ms_total": self.load_ns / 1e6}

    def read(self, store):
        # Both signed view and revision floor, plus authority key, must match.
        paths = store.cache_paths()
        with self.lock:
            current = (paths, identity(paths))
            if self.marker == current and self.value is not None:
                self.hits += 1
                return self.value
            self.marker = self.value = None
            self.misses += 1
            start = time.monotonic_ns()
            try:
                for _ in range(2):
                    before = (paths, identity(paths))
                    value = store._read_uncached()
                    after = (paths, identity(paths))
                    if before != after:
                        continue
                    if (value is not None and "binding" in value and "resolver" in value
                            and all(item is not None for item in after[1])):
                        self.marker, self.value = after, value
                    return value
                raise ValueError("Navigation snapshot changed during verification")
            finally:
                self.load_ns += time.monotonic_ns() - start
