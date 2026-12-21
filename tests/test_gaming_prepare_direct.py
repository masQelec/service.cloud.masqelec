"""Direct preparation checks the authenticated selection without resolve RPC."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from lib import gaming_remote_direct as direct, gaming_navigation as nav, gaming_catalog as c
from lib import gaming_mixed as mixed


class PrepareDirectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = "roms/gba/example.gba"
        self.gid = nav.game_id(self.path)
        self.gen = "c"*64
        self.identity = [1, 2, 4096, 3, 4]
        self.req = {"library": nav.LIBRARY, "generation": self.gen,
                    "system": "gba", "game": self.gid,
                    "reservation": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
        self.doc = {"manifest": {"generation": self.gen},
                    "index": {"games": {self.gid: {"platform": "gba", "format": "gba",
                    "resource_revision": c.digest(c.encode([self.path, 4096, 4]))}}},
                    "resolver": {"paths": {self.gid: self.path}}, "binding": {}}
        self.worker = object.__new__(direct.Direct)
        self.worker.root = self.root
        self.worker.boot = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        self.worker.mount = self.root / "emulators"
        self.worker.online = Mock(return_value={"route":"AVAILABLE"})
        self.worker.receipts = Mock(return_value=[{"id":1},{"id":2}])
        self.worker.remote_identity = Mock(return_value=self.identity)
        self.worker.interface = Mock()
        self.worker.pin = Mock(return_value={"generation":self.gen})
        self.worker.check_cancel = Mock()
        self.worker.clock = Mock(return_value=100.0)
        self.session = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

    def test_prepare_without_resolve(self):
        with patch.object(direct, "document", return_value=self.doc) as read, \
             patch.object(nav, "resolve", side_effect=AssertionError("resolve must not run")):
            result = self.worker.prepare(self.session, self.req)
        self.assertEqual(result["result"], "PREPARED")
        self.assertEqual(result["strategy"], "REMOTE_READ")
        self.assertEqual(read.call_count, 1)
        self.worker.remote_identity.assert_called_once_with(self.worker.mount / self.path)

    def test_reject_wrong_platform_and_library(self):
        with patch.object(direct, "document", return_value=self.doc):
            for req in (dict(self.req, system="nes"), dict(self.req, library="bad")):
                with self.assertRaises(mixed.Denied):
                    self.worker.resource(req)

    def test_reject_changed_resource_revision(self):
        self.worker.remote_identity.return_value = [1,2,8192,3,4]
        with patch.object(direct, "document", return_value=self.doc):
            with self.assertRaises(mixed.Denied):
                self.worker.resource(self.req)

    def test_reject_changed_generation(self):
        with patch.object(direct, "document", return_value=self.doc):
            with self.assertRaises(mixed.Denied):
                self.worker.prepare(self.session, dict(self.req, generation="d"*64))

if __name__ == "__main__":
    unittest.main()
