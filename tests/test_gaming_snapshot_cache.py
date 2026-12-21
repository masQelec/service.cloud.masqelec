from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from lib.gaming_snapshot_cache import SnapshotCache, using, active

class CacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = tuple(Path(folder.name) / x for x in ("view", "floor", "key"))
        for path in self.paths:
            path.write_text("test data")
            path.chmod(0o600)
        self.store = Mock()
        self.store.cache_paths.return_value = self.paths
        self.store._read_uncached.return_value = {"binding": {}, "resolver": {}, "index": {}}
        self.cache = SnapshotCache()

    def test_hot_read_once(self):
        for _ in range(8):
            self.cache.read(self.store)
        self.assertEqual(self.store._read_uncached.call_count, 1)
        self.assertEqual(self.cache.snapshot()["hits"], 7)

    def test_invalidate_each_authority_file(self):
        self.cache.read(self.store)
        for path in self.paths:
            temp = path.with_suffix(".new")
            temp.write_text("replacement")
            temp.chmod(0o600)
            temp.replace(path)
            self.cache.read(self.store)
        self.assertEqual(self.store._read_uncached.call_count, 4)

    def test_invalid_reload_never_returns_previous_view(self):
        self.cache.read(self.store)
        self.paths[1].write_text("new floor")
        self.store._read_uncached.side_effect = ValueError
        with self.assertRaises(ValueError):
            self.cache.read(self.store)

    def test_unsigned_not_cached(self):
        self.store._read_uncached.return_value = {"index": {}}
        self.cache.read(self.store)
        self.cache.read(self.store)
        self.assertEqual(self.store._read_uncached.call_count, 2)

    def test_scope_is_opt_in(self):
        self.assertIsNone(active())
        with using(self.cache):
            self.assertIs(active(), self.cache)
        self.assertIsNone(active())

    def test_changes_during_validation_do_not_publish_stale(self):
        def unstable():
            self.paths[0].write_text("x" * (self.paths[0].stat().st_size + 1))
            return {"binding": {}, "resolver": {}}
        self.store._read_uncached.side_effect = unstable
        with self.assertRaises(ValueError):
            self.cache.read(self.store)
        self.assertIsNone(self.cache.value)
        self.assertEqual(self.store._read_uncached.call_count, 2)

    def test_group_writable_authority_rejected_even_when_hot(self):
        self.cache.read(self.store)
        self.paths[2].chmod(0o660)
        with self.assertRaisesRegex(ValueError, "Unsafe navigation snapshot file"):
            self.cache.read(self.store)
        self.assertEqual(self.store._read_uncached.call_count, 1)

if __name__ == "__main__":
    unittest.main()
