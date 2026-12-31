import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, Mock

from lib import gaming_squashfs_volume as v
from lib import gaming_squashfs_adaptive as a


class MountProof(TestCase):
    def setUp(self):
        self.target = "/run/masqelec-test/mount"
        self.row = ("10 1 253:0 / "+self.target+
                    " ro,nosuid,nodev,noexec - squashfs /dev/dm-0 ro")
        self.remote = "20 1 0:42 / /remote ro - fuse.rclone remote: ro"

    def test_exact_mount(self):
        rows = v.records(self.row+"\n"+self.remote)
        self.assertEqual(v.require_mount(self.target, "253:0", rows=rows), "10")
        self.assertEqual(v.remote_check("/remote", "/remote/a", rows=rows),
                         ("20", "0:42", "remote:"))

    def test_replacement_nested_and_rw_rejected(self):
        for row in (self.row.replace("253:0", "253:1"),
                    self.row.replace("noexec", "exec"),
                    self.row.replace("dm-0 ro", "dm-0 rw"),
                    self.row.replace("10 1", "11 1"),
                    self.row+"\n"+self.row,
                    self.row+"\n"+self.row.replace("10 1", "12 10").replace(self.target, self.target+"/sub")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                v.require_mount(self.target, "253:0", "10", rows=v.records(row))

    def test_remote_nested_and_rw_rejected(self):
        for row in (self.remote.replace(" /remote ro ", " /remote rw "),
                    self.remote+"\n"+self.remote.replace("20 1", "21 20").replace("/remote ", "/remote/a ")):
            with self.assertRaises(ValueError):
                v.remote_check("/remote", "/remote/a", rows=v.records(row))

    def test_mismatch_refused_before_any_system_commands(self):
        record = a.reservation_record("a"*32, "b"*64, 4096, 8192, 0, "/remote/a")
        with patch.object(v, "run") as run, patch.object(v.subprocess, "run") as cmd:
            with self.assertRaisesRegex(ValueError, "RESERVATION_MISMATCH"):
                with v.volume({"data_blocks": 1}, Path("/remote"), Path("/remote/b"),
                              (), Path("/cache"), record, Path("/tree"), floor=0):
                    self.fail("admitted")
            run.assert_not_called()
            cmd.assert_not_called()

    def test_read_uses_pinned_descriptor(self):
        volume = v.Volume(Path(self.target), 99, "10", Mock())
        with patch.object(os, "pread", return_value=b"abc") as read:
            self.assertEqual(volume.read(12, 3), b"abc")
            read.assert_called_once_with(99, 3, 12)

    def test_cancel_before_loop_cleans_only_own_work(self):
        import tempfile
        from lib import native_port_manifest as native
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root/"tree"
            tree.write_bytes(b"x"*4096)
            work = root/"private"
            record = a.reservation_record("a"*32, "b"*64, 4096, 8192, 0, "/remote/a")
            record["work"] = str(work)
            # Redirect the otherwise fixed /run work path for this unprivileged fixture.
            with patch.object(a, "validate_record"), patch.object(v, "remote_check", return_value=()), \
                    patch.object(v, "absent", return_value=True), patch.object(v, "run") as run, \
                    patch.object(v.subprocess, "run") as cmd:
                with self.assertRaises(InterruptedError):
                    with v.volume({"data_blocks": 1, "tree_bytes": 4096,
                                   "tree_sha256": native.sha(tree.read_bytes())},
                                  Path("/remote"), Path("/remote/a"), (), root,
                                  record, tree, floor=0, cancelled=lambda: True):
                        self.fail("admitted")
                self.assertFalse(work.exists())
                self.assertTrue(tree.exists())
                run.assert_not_called()
                cmd.assert_not_called()


class AdmissionTests(TestCase):
    def test_authentication_and_lease(self):
        import test_gaming_squashfs_verity as fixtures
        from lib import gaming_squashfs_manifest as sq
        from lib import native_port_manifest as native
        # The existing fixture creates a genuine signing key and port manifest.
        f = fixtures.Verity()
        f.setUp()
        try:
            raw = sq.sign(f.body, f.port, f.key, f.public)
            # Fixture substitutes registry policy only; both signatures are real.
            registry = patch.object(native, "validate", native.validate_structure)
            registry.start()
            f.addCleanup(registry.stop)
            port_raw = native.sign(f.port, f.key, f.public)
            remote, cache = f.root/"remote", f.root/"cache"
            remote.mkdir()
            cache.mkdir()
            image = remote/f.body["image"]["path"]
            image.parent.mkdir(parents=True)
            image.write_bytes(f.payload)
            with patch.object(v, "remote_check", return_value=("20","0:42","remote:")), \
                    patch.object(v, "absent", return_value=True):
                with v.admitted(raw, port_raw, f.public, "Amlogic-ng.arm", remote,
                                cache, budget=8192, floor=0) as lease:
                    self.assertEqual(lease.image, image)
                    self.assertEqual(lease.record["descriptor"], native.sha(raw))
                    self.assertTrue((cache/".masqelec-reservation"/a.RECORD).exists())
                self.assertFalse((cache/".masqelec-reservation"/a.RECORD).exists())
                with self.assertRaises((ValueError, RuntimeError)):
                    with v.admitted(raw, port_raw, f.public, "invalid", remote, cache,
                                    budget=8192, floor=0):
                        self.fail("admitted")
        finally:
            f.doCleanups()
