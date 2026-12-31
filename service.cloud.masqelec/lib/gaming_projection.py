"""LAB POSIX view of exactly one authenticated Gaming selection.

This filesystem stores no media. All content reads go through the live
C05-B owner and only the bytes returned by the verifier reach FUSE.
"""
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
from time import monotonic_ns

import pyfuse3
import trio

from .gaming_ranges import VERSION

# Bound kernel readahead even when older FUSE negotiates differing read sizes.
PACK_READ_CHUNK = 128 * 1024
PACK_READ_LIMIT = 1024 * 1024


class ProjectionIOError(OSError):
    """The consumer was stopped after an unverifiable read."""


@dataclass
class Entry:
    inode: int
    parent: int
    data: bytes | None = None
    resource: str | None = None
    size: int = 0
    children: dict = field(default_factory=dict)

    @property
    def directory(self):
        return self.resource is None and self.data is None


class Projection(pyfuse3.Operations):
    enable_writeback_cache = False

    def __init__(self, adapter, identity, *, scoped_bind=False, kernel_cache=False):
        super().__init__()
        self.adapter, self.identity = adapter, dict(identity)
        self.scoped_bind = scoped_bind
        if kernel_cache and (not scoped_bind or not callable(getattr(adapter, "verify_open", None))):
            raise ValueError("PACK_KERNEL_CACHE_REQUIRES_VERIFIED_SCOPE")
        self.kernel_cache = kernel_cache
        root = pyfuse3.ROOT_INODE
        self.entries = {root: Entry(root, root)}
        self.failures = self.reads = self.served = self.elapsed_ns = self.max_ns = 0
        self.io_failure = trio.Event()
        self.worker = trio.CapacityLimiter(1)
        self.entrypoint, playlist, files = adapter.layout(VERSION, **self.identity)
        if hasattr(adapter, "directories"):
            for path in adapter.directories():
                self._insert(path)
        for path, resource, size in files:
            self._insert(path, resource=resource, size=size)
        if playlist is not None:
            self._insert(self.entrypoint, data=playlist, size=len(playlist))

    def _insert(self, path, **fields):
        names = path.split("/")
        directory = self.entries[pyfuse3.ROOT_INODE]
        for name in names[:-1]:
            key = os.fsencode(name)
            child = directory.children.get(key)
            if child is None:
                child = self._add(directory, key)
            if not child.directory:
                raise ValueError("Gaming path collision")
            directory = child
        self._add(directory, os.fsencode(names[-1]), **fields)

    def _add(self, directory, key, **fields):
        if key in directory.children:
            raise ValueError("Gaming path collision")
        node = Entry(len(self.entries) + 1, directory.inode, **fields)
        directory.children[key] = self.entries[node.inode] = node
        return node

    def _node(self, inode):
        try:
            return self.entries[inode]
        except KeyError:
            raise pyfuse3.FUSEError(errno.ENOENT) from None

    def _attr(self, node):
        attr = pyfuse3.EntryAttributes()
        attr.st_ino = node.inode
        permission = (0o555 if node.directory else 0o444) if self.scoped_bind else (
            0o500 if node.directory else 0o400)
        attr.st_mode = (stat.S_IFDIR if node.directory else stat.S_IFREG) | permission
        attr.st_nlink = 2 if node.directory else 1
        attr.st_size = node.size
        attr.st_uid, attr.st_gid = os.geteuid(), os.getegid()
        attr.st_blksize = 4096
        attr.st_blocks = (node.size + 511) // 512
        attr.entry_timeout = attr.attr_timeout = 1
        return attr

    def _metadata_guard(self):
        if hasattr(self.adapter, "check_metadata"):
            try:
                self.adapter.check_metadata()
            except (OSError, ValueError, RuntimeError):
                self.failures += 1
                self.io_failure.set()
                raise pyfuse3.FUSEError(errno.EIO) from None

    async def statfs(self, ctx):
        if not hasattr(self.adapter, "filesystem_info"):
            return await super().statfs(ctx)
        self._metadata_guard()
        try:
            info = self.adapter.filesystem_info()
        except (OSError, ValueError, RuntimeError):
            self.failures += 1
            self.io_failure.set()
            raise pyfuse3.FUSEError(errno.EIO) from None
        result = pyfuse3.StatvfsData()
        result.f_bsize = result.f_frsize = 4096
        result.f_blocks = (info["bytes"] + 4095) // 4096
        result.f_bfree = result.f_bavail = 0
        result.f_files = info["entries"]
        result.f_ffree = result.f_favail = 0
        result.f_namemax = 255
        return result

    async def lookup(self, parent_inode, name, ctx=None):
        self._metadata_guard()
        directory = self._node(parent_inode)
        if name == b".":
            return self._attr(directory)
        if name == b"..":
            return self._attr(self._node(directory.parent))
        child = directory.children.get(name)
        if child is None:
            raise pyfuse3.FUSEError(errno.ENOENT)
        return self._attr(child)

    async def getattr(self, inode, ctx=None):
        self._metadata_guard()
        return self._attr(self._node(inode))

    async def opendir(self, inode, ctx):
        self._metadata_guard()
        if not self._node(inode).directory:
            raise pyfuse3.FUSEError(errno.ENOTDIR)
        return inode

    async def readdir(self, inode, start_id, token):
        self._metadata_guard()
        for index, (name, child) in enumerate(self._node(inode).children.items(), 1):
            if index > start_id and not pyfuse3.readdir_reply(token, name, self._attr(child), index):
                break

    async def open(self, inode, flags, ctx):
        if self._node(inode).directory:
            raise pyfuse3.FUSEError(errno.EISDIR)
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise pyfuse3.FUSEError(errno.EROFS)
        if self.kernel_cache and self.io_failure.is_set():
            raise pyfuse3.FUSEError(errno.EIO)
        if hasattr(self.adapter, "verify_open"):
            began = monotonic_ns()
            try:
                await trio.to_thread.run_sync(self.adapter.verify_open, self._node(inode).resource,
                                              limiter=self.worker)
                self.adapter.finish_read(VERSION, **self.identity)
                if hasattr(self.adapter, "trace"):
                    self.adapter.trace("fuse_open_ok", self._node(inode).resource, duration_ns=monotonic_ns()-began)
            except (OSError, ValueError, RuntimeError):
                self.failures += 1
                self.io_failure.set()
                raise pyfuse3.FUSEError(errno.EIO) from None
        result = pyfuse3.FileInfo(fh=inode)
        # A fresh scoped mount belongs to exactly one immutable signed PACK.
        # Only that pilot can retain verified pages and use read-only mmap.
        cached = self.kernel_cache and self._node(inode).resource is not None
        result.direct_io = not cached
        result.keep_cache = cached
        return result

    async def read(self, inode, offset, count):
        node = self._node(inode)
        if node.data is not None:
            try:
                self.adapter.finish_read(VERSION, **self.identity)
            except (OSError, ValueError):
                raise pyfuse3.FUSEError(errno.EIO) from None
            return node.data[offset:offset + count]
        start = monotonic_ns()
        try:
            if self.kernel_cache:
                # Kernel readahead may request more than the verifier's 128 KiB
                # bound. Preserve exact offset/EOF and authenticate each chunk.
                if offset < 0 or not 0 <= count <= PACK_READ_LIMIT or self.io_failure.is_set():
                    raise OSError(errno.EIO, "Invalid or revoked PACK read")
                length = min(count, max(0, node.size-offset))
                parts = []
                for pos in range(0, length, PACK_READ_CHUNK):
                    size = min(PACK_READ_CHUNK, length-pos)
                    request = self.adapter.authorized_read(VERSION, **self.identity,
                        resource_id=node.resource, offset=offset+pos, count=size)
                    part = await trio.to_thread.run_sync(request, limiter=self.worker)
                    if len(part) != size or self.io_failure.is_set():
                        raise OSError(errno.EIO, "Short or revoked PACK read")
                    parts.append(part)
                data = b"".join(parts)
            else:
                request = self.adapter.authorized_read(VERSION, **self.identity, resource_id=node.resource,
                                                       offset=offset, count=count)
                data = await trio.to_thread.run_sync(request, limiter=self.worker)
            self.adapter.finish_read(VERSION, **self.identity)
            if self.io_failure.is_set():
                raise OSError(errno.EIO, "Gaming projection faulted")
            self.served += len(data)
            return data
        except (OSError, ValueError):
            self.failures += 1
            self.io_failure.set()
            raise pyfuse3.FUSEError(errno.EIO) from None
        finally:
            elapsed = monotonic_ns() - start
            self.reads += 1
            self.elapsed_ns += elapsed
            self.max_ns = max(self.max_ns, elapsed)
            if elapsed >= 50_000_000 and hasattr(self.adapter, "trace"):
                self.adapter.trace("fuse_slow_read", node.resource, duration_ns=elapsed, offset=offset, count=count)


# The worker must receive real kernel FUSE replies before sd_notify(READY).
# Do not open a resource: native bytes are forbidden before attach.
METADATA_TIMEOUT = 15
_METADATA_PROBE = """
import os, stat, sys
root, relative, inode, size, mode = sys.argv[1:]
base = os.lstat(root)
if not stat.S_ISDIR(base.st_mode) or base.st_ino != 1:
    raise SystemExit(1)
if relative.split('/')[0] not in os.listdir(root):
    raise SystemExit(1)
info = os.lstat(os.path.join(root, relative))
if (info.st_dev != base.st_dev or info.st_ino != int(inode)
        or stat.S_IFMT(info.st_mode) != int(mode) or info.st_size != int(size)):
    raise SystemExit(1)
"""


class ProjectionStartupError(ValueError):
    """Fixed diagnostic codes, never filenames or credentials."""


def projection_options(source):
    # libfuse3 negotiates max_read with INIT; forcing a value on the session
    # while pyfuse3 leaves conn.max_read at zero breaks the NG 3.16.2 runtime.
    flags = {flag for flag in pyfuse3.default_options
             if flag != "max_read" and not flag.startswith("max_read=")}
    return flags | {"ro", "noexec", "nosuid", "nodev", "default_permissions",
                    "allow_other", f"fsname={source}"}


async def probe_metadata(view, mount):
    # Descend one deterministic branch, preferring the actual launch file
    # (ROM/playlist), or a native leaf. Root readdir + leaf lookup/getattr
    # prove a live projection, not merely an entry in mountinfo.
    root = view.entries[pyfuse3.ROOT_INODE]
    node, names = root, []
    if view.entrypoint:
        for name in view.entrypoint.split("/"):
            names.append(name)
            node = node.children[os.fsencode(name)]
    else:
        pending = [(root, [])]
        while pending:
            node, names = pending.pop()
            if not node.directory:
                break
            pending.extend((child, names + [os.fsdecode(name)])
                           for name, child in sorted(node.children.items(), reverse=True))
        if node.directory:
            raise ProjectionStartupError("FUSE_METADATA_UNVERIFIED")
    if not names:
        raise ProjectionStartupError("FUSE_METADATA_UNVERIFIED")
    mode = stat.S_IFDIR if node.directory else stat.S_IFREG
    try:
        # A separate, cancellable process avoids blocking the Trio FUSE loop
        # and unlike an abandoned thread cannot leave a metadata reader alive.
        with trio.fail_after(METADATA_TIMEOUT):
            await trio.run_process(
                [sys.executable, "-EB", "-c", _METADATA_PROBE, str(mount),
                 "/".join(names), str(node.inode), str(node.size), str(mode)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except trio.TooSlowError as error:
        raise ProjectionStartupError("FUSE_METADATA_TIMEOUT") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise ProjectionStartupError("FUSE_METADATA_UNVERIFIED") from error


async def hold_projected(view, mount, *, source, ready, fault, watchdog=None):
    """Expose the exact closure until systemd stops the reservation worker."""
    if mount.is_symlink() or not mount.is_dir() or any(mount.iterdir()) or mount.stat().st_mode & 0o077:
        raise ValueError("Gaming projection requires an empty private mountpoint")
    failure = None
    stopping = False
    initialized = False

    async def monitor():
        while not view.io_failure.is_set():
            await trio.sleep(1)
            if watchdog():
                view.io_failure.set()
                return

    with trio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as stop:
        try:
            try:
                pyfuse3.init(view, str(mount), projection_options(source))
                initialized = True
            except Exception as error:
                raise ProjectionStartupError("FUSE_INIT_FAILED") from error
            async with trio.open_nursery() as nursery:
                async def run_fuse():
                    nonlocal failure
                    try:
                        await pyfuse3.main()
                        if not stopping:
                            failure = "FUSE_LOOP_EXITED"
                    except Exception:
                        if not stopping:
                            failure = "FUSE_LOOP_FAILED"
                    if failure:
                        view.io_failure.set()
                        nursery.cancel_scope.cancel()

                async def report_fault():
                    nonlocal failure
                    await view.io_failure.wait()
                    if failure is None:
                        failure = "FUSE_IO_FAILED"
                    # Preserve the reservation fence; the owner retires the
                    # mount after game exit. A failed startup must exit now.
                    fault(failure)
                    if not notified:
                        nursery.cancel_scope.cancel()

                notified = False
                nursery.start_soon(run_fuse)
                nursery.start_soon(report_fault)
                if watchdog is not None:
                    nursery.start_soon(monitor)
                try:
                    try:
                        await probe_metadata(view, mount)
                        # Give the loop a chance to report immediate INIT exit.
                        await trio.lowlevel.checkpoint()
                        if failure or view.io_failure.is_set():
                            failure = failure or "FUSE_METADATA_UNVERIFIED"
                        else:
                            try:
                                ready()
                                notified = True
                            except (OSError, ValueError, RuntimeError):
                                failure = "FUSE_READY_NOTIFY_FAILED"
                    except ProjectionStartupError as error:
                        failure = failure or str(error)
                    if failure is None:
                        async for _ in stop:
                            break
                finally:
                    stopping = True
                    pyfuse3.terminate()
                    nursery.cancel_scope.cancel()
            if failure:
                raise ProjectionStartupError(failure)
            if not notified:
                raise ProjectionStartupError("FUSE_METADATA_UNVERIFIED")
        except ProjectionStartupError as error:
            fault(str(error))
            raise
        finally:
            if initialized:
                pyfuse3.close(unmount=True)


async def run_projected(view, mount, argv, *, env=None, cwd=None, timeout):
    """Run a bounded lab consumer on the owner thread. Keep argv shell-free."""
    mount = Path(mount)
    if mount.is_symlink() or not mount.is_dir() or any(mount.iterdir()) or mount.stat().st_mode & 0o077:
        raise ValueError("Gaming projection requires an empty private mountpoint")
    flags = set(pyfuse3.default_options) | {"ro", "noexec", "fsname=gaming_verified"}
    pyfuse3.init(view, str(mount), flags)
    async def stop_after_read_failure(scope):
        await view.io_failure.wait()
        scope.cancel()

    try:
        async with trio.open_nursery() as nursery:
            nursery.start_soon(pyfuse3.main)
            try:
                with trio.CancelScope() as child:
                    nursery.start_soon(stop_after_read_failure, child)
                    with trio.fail_after(timeout):
                        result = await trio.run_process(argv, env=env, cwd=cwd, check=False,
                                                        capture_stdout=True, capture_stderr=True)
            finally:
                pyfuse3.terminate()
                nursery.cancel_scope.cancel()
    finally:
        pyfuse3.close(unmount=True)
    if view.io_failure.is_set():
        raise ProjectionIOError(errno.EIO, "Gaming consumer stopped after an unverifiable read")
    return result
