"""Direct preparation checks the authenticated selection without resolve RPC."""
import os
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
        self.worker.profile = self.root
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

    def real_resource(self):
        path = self.worker.mount / self.path
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fixture")
        fd = os.open(self.worker.mount, os.O_PATH | os.O_DIRECTORY)
        try:
            mount_id = direct.Direct.mount_id(fd)
        finally:
            os.close(fd)
        return path, mount_id

    def test_path_only_identity_uses_no_directory_read_open(self):
        from lib import gaming_timing
        path, mount_id = self.real_resource()
        captured = []
        calls = []
        real_open = os.open

        def observe_open(name, flags, *args, **kwargs):
            calls.append(flags)
            return real_open(name, flags, *args, **kwargs)

        with patch.object(direct.os, "open", side_effect=observe_open), \
                gaming_timing.using(lambda name, elapsed: captured.append(name)):
            identity = direct.Direct.remote_identity(self.worker, path, mount_id)
        info = path.stat()
        self.assertEqual(identity, [info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns])
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(flags & os.O_PATH and flags & os.O_NOFOLLOW for flags in calls))
        self.assertTrue(all(flags & os.O_DIRECTORY for flags in calls[:-1]))
        self.assertEqual(captured, ["fuse_root", "fuse_dirs", "fuse_leaf_lookup", "fuse_leaf_stat"])

    def test_path_only_rejects_directory_symlink_leaf_symlink_and_wrong_mount(self):
        path, mount_id = self.real_resource()
        with self.assertRaisesRegex(mixed.Denied, "MOUNT_CHANGED"):
            direct.Direct.remote_identity(self.worker, path, "0")
        alias = self.worker.mount / "alias"
        alias.symlink_to(path.parent, target_is_directory=True)
        with self.assertRaises(OSError):
            direct.Direct.remote_identity(self.worker, alias / path.name, mount_id)
        leaf_alias = path.parent / "alias.gba"
        leaf_alias.symlink_to(path)
        with self.assertRaisesRegex(mixed.Denied, "CLOUD_RESOURCE_UNVERIFIED"):
            direct.Direct.remote_identity(self.worker, leaf_alias, mount_id)

    def test_path_only_rejects_empty_file_and_escaping_path(self):
        path, mount_id = self.real_resource()
        path.write_bytes(b"")
        with self.assertRaisesRegex(mixed.Denied, "CLOUD_RESOURCE_UNVERIFIED"):
            direct.Direct.remote_identity(self.worker, path, mount_id)
        with self.assertRaisesRegex(mixed.Denied, "CLOUD_RESOURCE_UNVERIFIED"):
            direct.Direct.remote_identity(self.worker, self.worker.mount / ".." / "outside", mount_id)

    def test_prepare_without_resolve(self):
        with patch.object(direct, "document", return_value=self.doc) as read, \
             patch.object(nav, "resolve", side_effect=AssertionError("resolve must not run")):
            result = self.worker.prepare(self.session, self.req)
        self.assertEqual(result["result"], "PREPARED")
        self.assertEqual(result["strategy"], "REMOTE_READ")
        self.assertEqual(read.call_count, 1)
        self.worker.remote_identity.assert_called_once_with(self.worker.mount / self.path, 2)

    def test_prepare_stage_metrics_and_two_receipt_snapshots(self):
        from lib import gaming_timing
        captured = []
        with patch.object(direct, "document", return_value=self.doc), \
                gaming_timing.using(lambda name, elapsed: captured.append((name, elapsed))):
            self.worker.prepare(self.session, self.req)
        self.assertEqual(self.worker.receipts.call_count, 2)
        self.assertEqual({name for name, _ in captured},
                         {"admission", "catalogue", "route", "receipts_before", "fuse_identity", "receipts_after", "commit"})
        self.assertTrue(all(elapsed >= 0 for _, elapsed in captured))

    def test_changed_receipts_are_rejected_after_fuse_access(self):
        self.worker.receipts.side_effect = [[{"id": 1}, {"id": 2}], [{"id": 1}, {"id": 3}]]
        with patch.object(direct, "document", return_value=self.doc):
            with self.assertRaisesRegex(mixed.Denied, "MOUNT_CHANGED"):
                self.worker.resource(self.req)

    def test_arcade_and_new_dependencies_are_visible_not_directly_admitted(self):
        paths = ["roms/mame/clone.zip", "roms/neogeo/set.7z", "roms/psx/discs.m3u8",
                 "roms/apple2/disk.woz", "roms/gba/cart.gba", "bios/neogeo.zip"]
        rows = nav.index(paths)["games"]
        self.assertEqual(len(rows), 5)
        for path in paths[:4]:
            row = rows[nav.game_id(path)]
            self.assertEqual(row["availability"], "UNVERIFIED")
            self.assertFalse(direct.eligible(row))
        self.assertTrue(direct.eligible(rows[nav.game_id(paths[4])]))

    def test_receipts_use_one_mountinfo_sample_per_boundary(self):
        snapshot = "fixture"
        with patch.object(direct.slot.view, "read_mountinfo", return_value=snapshot) as read, \
                patch.object(direct.slot, "mount_receipt", side_effect=[
                    {"device": "1:2", "id": "1"}, {"device": "1:2", "id": "2"}]) as receipt, \
                patch.object(direct.slot, "owns_mount", return_value=True):
            direct.receipts()
        read.assert_called_once()
        self.assertEqual(receipt.call_count, 2)
        self.assertTrue(all(call.kwargs == {"raw": snapshot} for call in receipt.call_args_list))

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
