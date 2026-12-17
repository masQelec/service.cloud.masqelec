"""Slot 3 mount ownership and durable receipt checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import gaming_mount_view as view, gaming_slot3_runtime as slot


BASE = "22 1 7:0 / / ro,relatime shared:1 - squashfs /dev/loop0 ro\n"
ROOT = slot.plan.GAMING_ROOT
ALIAS = view.VIEW


def row(target, *, index=60, device="0:9", mode="ro", source="users_gaming_1:"):
    return f"{index} 22 {device} / {target} {mode} - fuse.rclone {source} ro\n"


class MountReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        self.raw = BASE + row(ROOT)
        self.identity = {"boot": "boot-a", "namespace": 100}
        for module, name, args in (
            (slot, "PROFILE", {"new": self.profile}),
            (view, "read_mountinfo", {"side_effect": lambda: self.raw}),
            (view, "identity", {"side_effect": lambda: self.identity}),
        ):
            patcher = patch.object(module, name, **args)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_root_bind_receipts_are_distinct_and_persistent(self):
        slot.mark_mount(ROOT)
        self.raw += row(ALIAS, index=61)
        slot.mark_mount(ALIAS)
        self.assertEqual(slot.topology(), "VIEW_PRESENT_RO_UNVERIFIED")
        for target in (ROOT, ALIAS):
            self.assertTrue(slot.owns_mount(target, slot.mount_receipt(target)))
            self.assertEqual(slot.receipt_path(target).stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(slot.mount_receipt(ROOT), slot.mount_receipt(ALIAS))

    def test_unmount_requires_same_boot_namespace_id_and_device(self):
        slot.mark_mount(ROOT)
        for changes, raw in (
            ({"boot": "boot-b"}, self.raw),
            ({"namespace": 101}, self.raw),
            ({}, BASE + row(ROOT, index=62)),
            ({}, BASE + row(ROOT, device="0:10")),
        ):
            with self.subTest(changes=changes, raw=raw):
                with (patch.dict(self.identity, changes),
                      patch.object(self, "raw", raw),
                      patch.object(slot.quiesce, "run_child") as run):
                    with self.assertRaises(ValueError):
                        slot.clean_mount(ROOT)
                    run.assert_not_called()
                    self.assertTrue(slot.receipt_path(ROOT).exists())

    def test_cleanup_deletes_receipt_only_after_owned_mount_disappears(self):
        slot.mark_mount(ROOT)

        def unmount(*args, **kwargs):
            self.raw = BASE
            return SimpleNamespace(returncode=0)

        with (patch.object(slot.quiesce, "run_child", side_effect=unmount) as run,
              patch.object(slot.journal, "_sync", wraps=slot.journal._sync) as sync):
            slot.clean_mount(ROOT)
            run.assert_called_once()
            sync.assert_called_once_with(self.profile)
        self.assertFalse(slot.receipt_path(ROOT).exists())

    def test_reject_foreign_stacked_nested_and_ambiguous_mounts(self):
        for raw in (
            "", "truncated", BASE + row(ROOT, index="bad"), BASE + row(ROOT, device="bad"),
            BASE + row(ROOT, source="another:"), BASE + row(ROOT, mode="ro,rw"),
            BASE + row(ROOT) + row(ROOT, index=62), BASE + row(ROOT + "/nested"),
        ):
            with self.subTest(raw=raw), patch.object(self, "raw", raw):
                with self.assertRaises(ValueError):
                    slot.mount_receipt(ROOT)
