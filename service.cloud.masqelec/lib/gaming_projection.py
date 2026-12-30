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
from time import monotonic_ns

import pyfuse3
import trio

from .gaming_ranges import VERSION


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

    def __init__(self, adapter, identity, *, scoped_bind=False):
        super().__init__()
        self.adapter, self.identity = adapter, dict(identity)
        self.scoped_bind = scoped_bind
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
        if hasattr(self.adapter, "verify_open"):
            try:
                await trio.to_thread.run_sync(self.adapter.verify_open, self._node(inode).resource,
                                              limiter=self.worker)
                self.adapter.finish_read(VERSION, **self.identity)
            except (OSError, ValueError, RuntimeError):
                self.failures += 1
                self.io_failure.set()
                raise pyfuse3.FUSEError(errno.EIO) from None
        result = pyfuse3.FileInfo(fh=inode)
        result.direct_io = True
        result.keep_cache = False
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


async def hold_projected(view, mount, *, source, ready, fault, watchdog=None):
    """Expose the exact closure until systemd stops the reservation worker."""
    if mount.is_symlink() or not mount.is_dir() or any(mount.iterdir()) or mount.stat().st_mode & 0o077:
        raise ValueError("Gaming projection requires an empty private mountpoint")
    flags = set(pyfuse3.default_options) | {
        "ro", "noexec", "nosuid", "nodev", "default_permissions", "allow_other",
        "max_read=131072", f"fsname={source}",
    }

    async def report_fault():
        await view.io_failure.wait()
        fault()

    async def monitor():
        while not view.io_failure.is_set():
            await trio.sleep(1)
            if watchdog():
                view.io_failure.set()
                return

    with trio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as stop:
        pyfuse3.init(view, str(mount), flags)
        try:
            async with trio.open_nursery() as nursery:
                nursery.start_soon(pyfuse3.main)
                nursery.start_soon(report_fault)
                if watchdog is not None:
                    nursery.start_soon(monitor)
                ready()
                try:
                    async for _ in stop:
                        break
                finally:
                    pyfuse3.terminate()
                    nursery.cancel_scope.cancel()
        finally:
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
