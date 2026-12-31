import copy
import unittest
from pathlib import Path
import tempfile
from unittest.mock import Mock

from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import native_port_manifest as native
import test_gaming_squashfs_foundation as fixtures


class Verity(unittest.TestCase):
    def setUp(self):
        fixtures.Foundation.setUp(self)
        self.body["schema"] = sq.VERITY_SCHEMA
        self.v = self.body["verity"] = {
            "format": 1, "algorithm": "sha256", "data_block_bytes": 4096,
            "hash_block_bytes": 4096, "data_blocks": 1,
            "hash_offset_bytes": 4096, "tree_bytes": 4096,
            "tree_sha256": native.sha(self.payload), "root_hash": "a"*64, "salt": "b"*64}

    def test_signed_v2_and_domain(self):
        raw = sq.sign(self.body, self.port, self.key, self.public)
        self.assertEqual(sq.authenticate(raw, self.port, self.public), self.body)
        self.assertTrue(sq.message(self.body).startswith(sq.VERITY_DOMAIN))
        env = native.decode(raw)
        env["body"]["verity"]["root_hash"] = "c"*64
        with self.assertRaises((ValueError, RuntimeError)):
            sq.authenticate(native.canonical(env), self.port, self.public)
        env["body"].pop("verity")
        env["body"]["schema"] = sq.SCHEMA
        with self.assertRaises((ValueError, RuntimeError)):
            sq.authenticate(native.canonical(env), self.port, self.public)

    def test_geometry_and_tree(self):
        self.assertEqual(sq.verity_tree_bytes(826530), 26669056)
        for key, bad in (("data_blocks", 2), ("hash_offset_bytes", 0), ("tree_bytes", 8192),
                         ("format", True), ("algorithm", "sha1"), ("salt", "x"*64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                sq.validate(dict(self.body, verity=dict(self.v, **{key: bad})), self.port)
        path = self.root/"tree"
        path.write_bytes(self.payload)
        dv.tree_check(path, self.v)
        link = self.root/"link"
        link.symlink_to(path)
        with self.assertRaises(OSError):
            dv.tree_check(link, self.v)
        path.write_bytes(b"x"*4096)
        with self.assertRaisesRegex(ValueError, "TREE_HASH"):
            dv.tree_check(path, self.v)
        self.assertIn("--no-superblock", dv.options(self.v))
        self.assertIn("--hash-offset=4096", dv.options(self.v))

    def test_dm_table_exact(self):
        table = "0 8 verity 1 7:8 7:16 4096 4096 1 1 sha256 "+self.v["root_hash"]+" "+self.v["salt"]
        names = {"7:8": "/image", "7:16": "/tree"}
        args = (self.v, "/image", "/tree", names.get, lambda _: True)
        dv.table_check(table, *args)
        for bad in (table+" 1 ignore_corruption", table.replace("7:16", "7:8"),
                    table.replace("0 8", "0 16"), table.replace("sha256", "sha1")):
            with self.assertRaises(ValueError):
                dv.table_check(bad, *args)
        with self.assertRaises(ValueError):
            dv.table_check(table, *args[:-1], lambda _: False)

    def test_old_cache_does_not_duplicate_vfs(self):
        from lib import gaming_squashfs_cache as provider
        raw = sq.sign(self.body, self.port, self.key, self.public)
        cache = Mock()
        with self.assertRaisesRegex(ValueError, "VERITY_PROVIDER_HOLD"):
            provider.prepare(cache, raw, self.port, self.public, "Amlogic-ng.arm",
                             "boot", "session", "a"*64, Mock())
        cache.prepare.assert_not_called()


class Schedule(unittest.TestCase):
    def config(self, size, **kwargs):
        config = {"strategy": "PRELOAD_PROGRESSIVE", "preload_bytes": sq.BLOCK+1,
                  "priority_blocks": [2], "background_bytes_s": sq.MIB,
                  "read_ahead_mib": 16, "read_chunk_mib": 4,
                  "read_streams": 2, "adaptive": True, "validated": False}
        config.update(kwargs)
        return config

    def test_plan_and_short_final_block(self):
        size = 2*sq.BLOCK+4096
        first, rest = dv.plan(size, self.config(size))
        self.assertEqual((first, rest), ((2, 0), (1,)))
        calls = []
        def read(off, n):
            calls.append((off, n))
            return bytes(n)
        self.assertEqual(dv.prefetch(size, first, read), (sq.BLOCK+4096, True))
        self.assertEqual(calls, [(2*sq.BLOCK, 4096), (0, sq.BLOCK)])
        self.assertEqual(dv.plan(size, self.config(size, strategy="PRELOAD_FULL",
                                                  preload_bytes=size)), ((0,1,2), ()))

    def test_cancel_failure_and_guard(self):
        size = 2*sq.BLOCK
        read = Mock(side_effect=lambda o,n: bytes(n))
        guard = Mock()
        self.assertEqual(dv.prefetch(size, (0,1), read, guard=guard,
                                     cancelled=lambda: read.call_count > 0), (sq.BLOCK, False))
        self.assertEqual(guard.call_count, 2)
        with self.assertRaisesRegex(ValueError, "SHORT_READ"):
            dv.prefetch(size, (0,), lambda *_: b"")
        with self.assertRaisesRegex(ValueError, "RANGE"):
            dv.prefetch(size, (0,0), read)
        with self.assertRaises(RuntimeError):
            dv.prefetch(size, (0,), read, guard=Mock(side_effect=RuntimeError))

    def test_admission_and_throttle(self):
        self.assertTrue(dv.admission(100, budget=100, free=110, reserve=10))
        self.assertFalse(dv.admission(100, budget=99, free=110, reserve=10))
        self.assertFalse(dv.admission(100, budget=100, free=109, reserve=10))
        self.assertTrue(dv.admission(100, budget=100, free=60, reserve=10, allocated=50))
        now = [0.]
        def sleep(s):
            now[0] += s
        self.assertEqual(dv.prefetch(4096, (0,), lambda _,n: bytes(n), rate=4096,
                                    clock=lambda: now[0], sleep=sleep), (4096, True))
        self.assertAlmostEqual(now[0], 1)
