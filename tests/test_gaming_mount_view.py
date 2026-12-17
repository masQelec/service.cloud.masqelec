import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import gaming_mount_view as view, quiesce, storage_observation
from lib import rclone_two_mount_plan as plan
from test_storage_observation_gaming import media_v2


def row(mid, device, target, *, flags="ro", root="/", kind="fuse.rclone", source="gaming_crypt:"):
    return f"{mid} 1 {device} {root} {target} {flags} - {kind} {source} ro\n"


BASE = row(1, "8:1", "/storage", kind="ext4", source="/dev/test", flags="rw")
SLOT = row(30, "0:30", plan.GAMING_ROOT)
ALIAS = row(31, "0:30", view.VIEW)


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = BASE + SLOT
        self.calls = []

    def run_mount(self, action):
        self.calls.append(action)
        self.raw = BASE + SLOT + (ALIAS if action == "attach" else "")
        return True

    def change(self, action, **kwargs):
        return view.mutate(action, **dict(dict(authorized=True, root=self.root,
                            read=lambda: self.raw, check_target=lambda: True,
                            run=self.run_mount, context=lambda: {"boot": "fixture", "namespace": 42}), **kwargs))

    def test_exact_topology(self):
        self.assertEqual(view.observe(BASE).state, "ABSENT")
        self.assertEqual(view.observe(BASE + SLOT).state, "SLOT_PRESENT")
        self.assertEqual(view.observe(BASE + SLOT + ALIAS).state, "VIEW_PRESENT_RO_UNVERIFIED")

    def test_reject_foreign_stacked_nested_and_writable(self):
        for raw in (BASE + ALIAS, BASE + SLOT + ALIAS + ALIAS,
                    BASE + SLOT + row(31, "0:31", view.VIEW),
                    BASE + SLOT + row(31, "0:30", view.VIEW, root="/roms"),
                    BASE + SLOT + row(31, "0:30", view.VIEW, flags="rw"),
                    BASE + row(30, "0:30", plan.GAMING_ROOT, flags="rw"),
                    BASE + row(30, "0:30", plan.GAMING_ROOT, source="gaming:"),
                    BASE + SLOT + row(31, "0:30", view.VIEW + "/roms"),
                    BASE + SLOT + row(31, "0:30", plan.GAMING_ROOT + "/roms")):
            self.assertEqual(view.observe(raw).state, "BLOCKED_TOPOLOGY", raw)
        self.assertEqual(view.observe("truncated").state, "UNKNOWN")

    def test_attach_detach_idempotent(self):
        self.assertEqual(self.change("attach"), "ATTACHED_RO_UNVERIFIED")
        self.assertEqual(self.change("attach"), "UNCHANGED_RO_UNVERIFIED")
        self.assertEqual(self.change("detach"), "DETACHED")
        self.assertEqual(self.change("detach"), "ABSENT")
        self.assertEqual(self.calls, ["attach", "detach"])

    def test_refuse_nonempty_target_or_missing_authorization(self):
        self.assertEqual(self.change("attach", check_target=lambda: False), "BLOCKED_TARGET")
        self.assertEqual(self.change("attach", authorized=False), "BLOCKED_AUTHORIZATION")
        self.assertEqual(self.calls, [])

    def test_refuse_foreign_or_unowned_bind(self):
        self.raw += ALIAS
        self.assertEqual(self.change("attach"), "BLOCKED_TOPOLOGY")
        self.assertEqual(self.change("detach"), "BLOCKED_RECONCILIATION")
        self.assertEqual(self.calls, [])

    def test_busy_or_failed_command_preserves_receipt(self):
        self.assertEqual(self.change("attach", run=lambda _: False), "BLOCKED_MOUNT_FAILED")
        self.assertEqual(self.change("attach"), "ATTACHED_RO_UNVERIFIED")
        self.assertEqual(self.change("detach", run=lambda _: False), "BLOCKED_UNMOUNT_FAILED")
        self.assertEqual(self.change("detach"), "DETACHED")

    def test_uncertain_mutation_blocks_future_operations(self):
        def unexpected(action):
            self.calls.append(action)
            self.raw += row(31, "0:33", view.VIEW)
            return True
        self.assertEqual(self.change("attach", run=unexpected), "BLOCKED_RECONCILIATION")
        self.raw = BASE + SLOT
        self.assertEqual(self.change("attach"), "BLOCKED_RECONCILIATION")
        self.assertEqual(self.calls, ["attach"])
        self.assertEqual(self.change("reconcile"), "RECONCILED_ABSENT")
        self.assertEqual(self.change("attach"), "ATTACHED_RO_UNVERIFIED")

    def test_reconcile_does_not_adopt_interrupted_attach(self):
        before = view.observe(self.raw)
        context = {"boot": "fixture", "namespace": 42}
        quiesce.write_state(self.root, view.STATE, view.receipt("attaching", context, before))
        self.raw += ALIAS
        self.assertEqual(self.change("reconcile"), "BLOCKED_RECONCILIATION")
        self.assertEqual(self.change("detach"), "BLOCKED_RECONCILIATION")
        self.assertEqual(self.calls, [])

    def test_reconcile_interrupted_detach_restores_owned_receipt(self):
        self.assertEqual(self.change("attach"), "ATTACHED_RO_UNVERIFIED")
        record = quiesce.read_state(self.root, view.STATE)
        quiesce.write_state(self.root, view.STATE, {**record, "phase": "detaching"})
        self.assertEqual(self.change("reconcile"), "RECONCILED_ATTACHED_RO_UNVERIFIED")
        self.assertEqual(self.change("detach"), "DETACHED")

    def test_gate_and_namespace_identity(self):
        quiesce.write_state(self.root, "session-v1", {"mode": "GAMING"})
        self.assertEqual(self.change("attach"), "BLOCKED_ADMISSION")
        quiesce.write_state(self.root, "session-v1", {"mode": "NORMAL"})
        self.assertEqual(self.change("attach"), "ATTACHED_RO_UNVERIFIED")
        self.assertEqual(self.change("detach", context=lambda: {"boot": "fixture", "namespace": 43}),
                         "BLOCKED_RECONCILIATION")
        self.assertEqual(self.calls, ["attach"])

    def test_target_requires_trusted_empty_directory(self):
        good = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
        with patch.object(Path, "lstat", return_value=good), patch.object(os, "scandir") as scan:
            scan.return_value.__enter__.return_value = iter(())
            self.assertTrue(view.empty_target())
            scan.return_value.__enter__.return_value = iter((object(),))
            self.assertFalse(view.empty_target())
        for mode, uid in ((stat.S_IFLNK | 0o777, 0), (stat.S_IFDIR | 0o777, 0),
                          (stat.S_IFDIR | 0o755, 1000)):
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=0)):
                self.assertFalse(view.empty_target())

    def test_coreelec_root_exception_is_scoped_and_requires_read_only(self):
        target = Path(view.VIEW)
        root = Path("/")
        ro_root = row(22, "7:0", "/", kind="squashfs", source="/dev/loop0")
        normal = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_gid=0)

        def allowed(raw=ro_root + BASE, *, flags=os.ST_RDONLY, path=root,
                    mode=stat.S_IFDIR | 0o775, uid=0, gid=0, nonempty=False, target=target):
            unusual = SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)
            with (patch.object(view, "read_mountinfo", return_value=raw),
                  patch.object(Path, "lstat", autospec=True,
                               side_effect=lambda file: unusual if file == path else normal),
                  patch.object(os, "statvfs", return_value=SimpleNamespace(f_flag=flags)),
                  patch.object(os, "scandir") as scan):
                scan.return_value.__enter__.return_value = iter((1,) if nonempty else ())
                return view.empty_target(target)

        self.assertTrue(allowed())
        self.assertTrue(allowed(target=Path(plan.GAMING_ROOT)))
        for kwargs in (
            {"flags": 0},
            {"raw": ro_root.replace(" / / ro ", " / / rw ") + BASE},
            {"raw": ro_root.replace("/dev/loop0 ro", "/dev/loop0 rw") + BASE},
            {"raw": BASE},
            {"raw": ro_root + ro_root + BASE},
            {"raw": "truncated"},
            {"mode": stat.S_IFDIR | 0o777},
            {"mode": stat.S_IFLNK | 0o775},
            {"gid": 1000},
            {"uid": 1000},
            {"path": Path("/storage")},
            {"path": target},
            {"raw": ro_root + BASE + ALIAS},
            {"raw": ro_root + BASE + row(41, "0:41", view.VIEW + "/foreign")},
            {"nonempty": True},
        ):
            with self.subTest(**kwargs):
                self.assertFalse(allowed(**kwargs))

    def test_internal_observation_does_not_change_media_health(self):
        mountinfo = self.root / "mountinfo"
        mountinfo.write_text(BASE + SLOT + ALIAS)
        with patch.object(storage_observation.storage_retry, "link_available", return_value=False):
            result = storage_observation.read(self.root, mountinfo=mountinfo)
        self.assertEqual(result["presence"], "ABSENT")
        self.assertEqual(result["gaming_presence"], "PRESENT_READ_ONLY")
        self.assertEqual(result["gaming_view"], "VIEW_PRESENT_RO_UNVERIFIED")
        self.assertEqual(result["gaming_mount_health"], "UNVERIFIED")
        mountinfo.write_text(BASE + SLOT + ALIAS + media_v2())
        with patch.object(storage_observation.storage_retry, "link_available", return_value=False):
            result = storage_observation.read(self.root, mountinfo=mountinfo)
        self.assertEqual(result["presence"], "PRESENT")
        self.assertEqual(result["gaming_view"], "VIEW_PRESENT_RO_UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
