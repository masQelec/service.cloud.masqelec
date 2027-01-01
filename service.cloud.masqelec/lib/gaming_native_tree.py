"""Experimental native-tree verifier for the existing projection worker.

Not an IPC endpoint. A caller must own a live mixed reservation and furnish
its admission guard and pinned source. No executable is included in the tree.
"""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import json
import sys
import os
from pathlib import Path
import stat
import tempfile
import threading
import time

from . import gaming_native_catalog as catalog
from . import native_port_manifest as native

VERSION = "native-tree/1"
READ_MAX = 131072
CHUNK = 1024 * 1024
CACHE_MAX = 512 * 1024 * 1024
CACHE_FILES = 128


class Selection:
    """Bind the exact signed envelope to the authenticated navigation snapshot."""
    def __init__(self, raw, navigation, public):
        body = catalog.authenticate(raw, navigation, public)
        self.navigation = dict(body["navigation"])
        self.port = body["port"]
        self.digest = native.sha(raw)
        self.identity = {
            "port_id": self.port["port_id"], "variant": self.port["variant"],
            "resource_revision": self.port["revision"], "manifest_digest": self.digest,
        }

    def check(self, identity):
        native.require(identity == self.identity, "NATIVE_SELECTION_CHANGED")


class FencedSource:
    """Reuse the direct transport's descriptor and mount ownership fences."""
    def __init__(self, direct, selection, receipts, guard):
        self.direct, self.selection, self.receipts, self.guard = direct, selection, receipts, guard
        self.identities = {}

    def check(self):
        self.guard()
        native.require(self.direct.online(self.direct.root)["route"] == "AVAILABLE", "OFFLINE")
        native.require(self.direct.receipts() == self.receipts, "MOUNT_CHANGED")

    def verify(self, name, size):
        self.check()
        path = self.direct.mount / self.selection.port["remote_root"] / name
        mount_id = self.receipts[1]["id"]
        identity = self.direct.remote_identity(path, mount_id, allow_empty=True)
        native.require(identity[2] == size, "NATIVE_SOURCE_SIZE")
        native.require(self.identities.setdefault(name, identity) == identity, "NATIVE_SOURCE_CHANGED")
        return path, mount_id, identity

    @contextmanager
    def open(self, name, size):
        path, mount_id, identity = self.verify(name, size)
        with self.direct.remote_stream(path, mount_id, identity) as stream:
            yield stream
        self.check()


class VerifiedTree:
    """Only fully verified files may enter a bounded anonymous-file LRU.

    The guard is checked even on cache hits. Any I/O or authorization failure
    poisons the reservation; retry requires a fresh authenticated reservation.
    """
    def __init__(self, selection, source, cache_dir, *, budget=CACHE_MAX, metadata_guard=None, read_guard=None,
                 reserve=CHUNK, clock=time.monotonic, trace_enabled=False):
        native.require(type(budget) is int and 0 < budget <= CACHE_MAX, "NATIVE_CACHE_BUDGET")
        native.require(type(reserve) is int and reserve >= CHUNK, "NATIVE_CACHE_SPACE")
        self.selection, self.source, self.budget = selection, source, budget
        self.reserve, self.clock = reserve, clock
        self.progress_lock = threading.Lock()
        self.activity = None
        self.stall_fault = threading.Event()
        self.metadata_guard = metadata_guard or source.check
        self.read_guard = read_guard or (lambda: None)
        entries = native.validate_entries(selection.port["entries"], prepared_marker=False)
        self.files = {r["path"]: dict(r) for r in entries if r["kind"] == "file"}
        self.dirs = tuple(r["path"] for r in entries if r["kind"] == "directory")
        native.require(max(r["bytes"] for r in self.files.values()) <= budget, "NATIVE_FILE_BUDGET")
        self.cache_dir = Path(cache_dir)
        info = self.cache_dir.lstat()
        native.require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                       and stat.S_IMODE(info.st_mode) == 0o700, "NATIVE_CACHE_DIRECTORY")
        self.lock = threading.RLock()
        self.cache = OrderedDict()
        self.used = 0
        self.failed = False
        self.closed = False
        self.trace_enabled = trace_enabled
        self.trace_lock = threading.Lock()
        self.trace_count = 0
        self.trace_seen = set()
        self.trace_start = time.monotonic_ns()

    def trace(self, event, name, **fields):
        # Bounded diagnostic only; never authorizes or changes a read.
        if not self.trace_enabled or name not in self.files:
            return
        with self.trace_lock:
            if self.trace_count >= 8192:
                return
            self.trace_count += 1
            row = dict(event=event, path=name, seq=self.trace_count,
                       elapsed_ns=time.monotonic_ns()-self.trace_start, **fields)
            try:
                print("NATIVE_TREE_TRACE " + json.dumps(row, ensure_ascii=True),
                      file=sys.stderr, flush=True)
            except (OSError, ValueError):
                pass

    def _progress(self):
        with self.progress_lock:
            self.activity = self.clock()

    def stalled(self, seconds):
        # Independent lock: a remote read may be holding the file-cache lock.
        with self.progress_lock:
            if self.activity is not None and self.clock() - self.activity >= seconds:
                self.stall_fault.set()
            return self.stall_fault.is_set()

    def _check(self):
        native.require(not self.failed and not self.closed and not self.stall_fault.is_set(), "NATIVE_RESERVATION_FAULTED")
        self.read_guard()
        self.source.check()

    def _clear(self):
        for stream in self.cache.values():
            stream.close()
        self.cache.clear()
        self.used = 0

    def close(self):
        with self.lock:
            self.closed = True
            self._clear()

    @contextmanager
    def _operation(self):
        with self.lock:
            try:
                self._progress()
                self._check()
                yield
                self._check()
            except (OSError, ValueError, RuntimeError):
                self.failed = True
                self._clear()
                raise
            finally:
                with self.progress_lock:
                    self.activity = None

    def _file(self, name):
        native.require(name in self.files, "NATIVE_RESOURCE_NOT_IN_MANIFEST")
        row = self.files[name]
        if name in self.cache:
            self.source.verify(name, row["bytes"])
            self.cache.move_to_end(name)
            return self.cache[name]
        size = row["bytes"]
        started = time.monotonic_ns()
        self.trace("fetch_start", name, size=size)
        while self.cache and (self.used + size > self.budget or len(self.cache) >= CACHE_FILES):
            old, stream = self.cache.popitem(last=False)
            stream.close()
            self.used -= self.files[old]["bytes"]
        fs = os.statvfs(self.cache_dir)
        native.require(fs.f_bavail * fs.f_frsize >= size + self.reserve, "NATIVE_CACHE_SPACE")
        stream = tempfile.TemporaryFile(dir=self.cache_dir)
        try:
            digest = hashlib.sha256()
            remaining = size
            with self.source.open(name, size) as remote:
                while remaining:
                    self._check()
                    raw = remote.read(min(remaining, CHUNK))
                    native.require(isinstance(raw, bytes) and 0 < len(raw) <= remaining,
                                   "NATIVE_SHORT_READ")
                    digest.update(raw)
                    stream.write(raw)
                    remaining -= len(raw)
                    self._progress()
                native.require(remote.read(1) == b"", "NATIVE_SOURCE_GREW")
            native.require(digest.hexdigest() == row["sha256"], "NATIVE_HASH_MISMATCH")
            self._check()
            stream.flush()
            self.cache[name] = stream
            self.used += size
            self.trace("fetch_ok", name, size=size, duration_ns=time.monotonic_ns()-started)
            return stream
        except BaseException:
            self.trace("fetch_error", name, duration_ns=time.monotonic_ns()-started)
            stream.close()
            raise

    def verify_open(self, name):
        # Necessary even for zero-byte resources, for which FUSE may never read.
        self.trace("open", name)
        with self._operation():
            self._file(name)
            self.source.verify(name, self.files[name]["bytes"])

    def read(self, name, offset, count):
        with self._operation():
            native.require(type(offset) is int and type(count) is int and
                           offset >= 0 and 0 <= count <= READ_MAX, "NATIVE_READ_RANGE")
            if self.trace_enabled and name in self.files and name not in self.trace_seen:
                self.trace_seen.add(name)
                self.trace("first_read", name, offset=offset, count=count)
            stream = self._file(name)
            size = self.files[name]["bytes"]
            if offset >= size:
                return b""
            stream.seek(offset)
            length = min(count, size-offset)
            data = stream.read(length)
            self.source.verify(name, size)
            native.require(len(data) == length, "NATIVE_CACHE_SHORT_READ")
            return data

    # Adapter shape shared with the existing FUSE worker. Reservation ownership
    # remains a caller precondition, not a second session manager.
    def check_metadata(self):
        # Caller must supply the reservation metadata fence (PREPARED/OFFERED
        # may inspect layout). It must never authorize bytes.
        native.require(not self.failed and not self.closed and not self.stall_fault.is_set(), "NATIVE_RESERVATION_FAULTED")
        self.metadata_guard()

    def directories(self):
        self.check_metadata()
        return self.dirs

    def filesystem_info(self):
        self.check_metadata()
        return {"bytes": sum(row["bytes"] for row in self.files.values()),
                "entries": len(self.files) + len(self.dirs) + 1}

    def layout(self, version, **identity):
        self.selection.check(identity)
        self.check_metadata()
        return None, None, [(p, p, r["bytes"]) for p, r in self.files.items()]

    def authorized_read(self, version, *, resource_id, offset, count, **identity):
        self.selection.check(identity)
        return lambda: self.read(resource_id, offset, count)

    def finish_read(self, version, **identity):
        self.selection.check(identity)
        with self._operation():
            pass
