"""PACK-only buffered FUSE policy, runnable without /dev/fuse or Trio."""
import asyncio
import errno
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import lib


class KernelCache(unittest.TestCase):
    def setUp(self):
        async def run_sync(fn, *args, **kwargs):
            return fn(*args)
        fuse = SimpleNamespace(Operations=object, ROOT_INODE=1,
                               FileInfo=SimpleNamespace, FUSEError=OSError)
        trio = SimpleNamespace(Event=asyncio.Event, CapacityLimiter=lambda n: n,
                               to_thread=SimpleNamespace(run_sync=run_sync))
        name = 'lib._pack_r02_projection_test'
        spec = importlib.util.spec_from_file_location(name, Path(next(iter(lib.__path__))) / 'gaming_projection.py')
        self.mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'pyfuse3': fuse, 'trio': trio, name: self.mod}):
            spec.loader.exec_module(self.mod)
        self.data = bytes(range(256))*2048
        self.adapter = SimpleNamespace(layout=lambda *a, **k: (None, None, [('game.bin', 'game.bin', len(self.data))]),
                                       verify_open=Mock(), finish_read=Mock())
        self.adapter.authorized_read = Mock(side_effect=lambda *a, offset, count, **k: lambda: self.data[offset:offset+count])

    def view(self, cached):
        return self.mod.Projection(self.adapter, {}, scoped_bind=True, kernel_cache=cached)

    def test_explicit_scope_and_policy(self):
        with self.assertRaisesRegex(ValueError, 'REQUIRES_VERIFIED_SCOPE'):
            self.mod.Projection(self.adapter, {}, kernel_cache=True)
        for cached in (False, True):
            with self.subTest(cached=cached):
                view = self.view(cached)
                result = asyncio.run(view.open(2, os.O_RDONLY, None))
                self.assertEqual(result.direct_io, not cached)
                self.assertEqual(result.keep_cache, cached)
                self.adapter.verify_open.assert_called_with('game.bin')
                with self.assertRaises(OSError):
                    asyncio.run(view.open(2, os.O_WRONLY, None))

    def test_large_read_and_eof(self):
        view = self.view(True)
        count = 400000
        self.assertEqual(asyncio.run(view.read(2, 17, count)), self.data[17:17+count])
        self.assertEqual(self.adapter.authorized_read.call_count, 4)
        self.assertTrue(all(c.kwargs['count'] <= 131072 for c in self.adapter.authorized_read.call_args_list))
        self.assertEqual(asyncio.run(view.read(2, len(self.data)-3, 4096)), self.data[-3:])
        self.assertEqual(asyncio.run(view.read(2, len(self.data), 4096)), b'')

    def test_no_read_after_fault_or_failed_open(self):
        view = self.view(True)
        self.adapter.verify_open.side_effect = ValueError('NOT_RUNNING')
        with self.assertRaises(OSError):
            asyncio.run(view.open(2, os.O_RDONLY, None))
        self.assertTrue(view.io_failure.is_set())
        with self.assertRaises(OSError):
            asyncio.run(view.read(2, 0, 4))
        self.adapter.authorized_read.assert_not_called()

    def test_short_chunk_poisoned(self):
        view = self.view(True)
        self.adapter.authorized_read.side_effect = lambda *a, **kw: lambda: b'x'
        with self.assertRaises(OSError):
            asyncio.run(view.read(2, 0, 4096))
        self.assertTrue(view.io_failure.is_set())

    def test_revocation_after_chunks(self):
        view = self.view(True)
        self.adapter.finish_read.side_effect = ValueError('REVOKED')
        with self.assertRaises(OSError):
            asyncio.run(view.read(2, 0, 400000))
        self.assertTrue(view.io_failure.is_set())
