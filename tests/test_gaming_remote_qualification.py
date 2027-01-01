import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gaming_import_transfer import Rclone
import gaming_remote_qualification as q


class BindingTests(unittest.TestCase):
    def test_exact_mount_binding(self):
        raw = "18 1 0:44 / /home/u/GamingCloud rw,nosuid - fuse.rclone users_gaming_1: rw\n"
        self.assertEqual(q.mount_entry(Path("/home/u/GamingCloud"), raw), ("18", False))
        with self.assertRaises(ValueError):
            q.mount_entry(Path("/home/u/GamingCloud"), raw.replace("users_gaming_1:", "other:"))
        with self.assertRaises(ValueError):
            q.mount_entry(Path("/home/u/GamingCloud"), raw * 2)

    def test_mount_paths_and_config(self):
        mount = Path("/home/u/GamingCloud")
        args = ["rclone", "mount", "users_gaming_1:", str(mount), "--config=/home/u/private.conf",
                "--vfs-cache-mode", "writes", "--cache-dir", "/home/u/cache"]
        self.assertEqual(q.mount_args(args, {}, mount),
                         (Path("/home/u/private.conf"), "writes", Path("/home/u/cache")))
        for bad in (["--onedrive-drive-id", "other"], ["--filter", "- *"],
                    ["--config", "/other"]):
            with self.assertRaises(ValueError):
                q.mount_args(args + bad, {}, mount)
        with self.assertRaises(ValueError):
            q.mount_args(args, {"RCLONE_CONFIG_USERS_GAMING_1_DRIVE_ID": "other"}, mount)
        self.assertIsNone(q.mount_args(args, {}, Path("/other")))

    def test_config_pins_identity_not_oauth(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config"
            def write(id, token):
                path.write_text("[users_gaming_1]\ntype=onedrive\ndrive_id="+id+"\ntoken="+token+"\n")
                path.chmod(0o600)
            write("drive1", "token1")
            before = q.private_config(path)
            write("drive1", "token2")
            self.assertEqual(before, q.private_config(path))
            write("drive2", "token2")
            self.assertNotEqual(before, q.private_config(path))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                q.private_config(path)

    def test_inventory_compare(self):
        binding = SimpleNamespace()
        with patch.object(q, "mount_inventory", return_value={"roms/gba/a.gba": 1}), \
             patch.object(q, "direct_inventory", return_value={"roms/gba/a.gba": 2, "bios/a": 1}):
            self.assertEqual(q.compare(binding, None), {"mount_files": 1, "direct_files": 2,
                "mount_only": 0, "direct_only": 1, "size_mismatches": 1})

    def test_inventory_changed(self):
        with patch.object(q, "mount_inventory", side_effect=[{}, {"bios/a": 1}]), \
             patch.object(q, "direct_inventory", return_value={}):
            with self.assertRaises(ValueError):
                q.compare(None, None)

    def test_visibility(self):
        self.assertTrue(q.visible("roms/gba/test.gba", 12))
        for path in ("roms/gba/.hidden/a.gba", "roms/gba/saves/x.gba", "roms/gba/../x.gba"):
            self.assertFalse(q.visible(path, 12))

    def test_no_production_capability(self):
        remote = q.DirectRead(SimpleNamespace(config="/dev/null", binary="/usr/bin/rclone"))
        for method in (remote.verify_binding, remote.upload, remote.promote, remote.digest):
            with self.assertRaises(ValueError):
                method("anything")

    def test_probe_id_and_path(self):
        for job in ("../x", "abc", "A"*32, ""):
            with self.assertRaises(ValueError):
                q.probe_prefix(job)
        with self.assertRaises(ValueError):
            q.Probe(None, "a"*32).path("../roms")


@unittest.skipUnless(shutil.which("rclone"), "local rclone required")
class RealProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dest = self.root / "remote"
        self.dest.mkdir()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.remote = Rclone(self.dest, "/dev/null", binary=shutil.which("rclone"))
        self.remote.command = self.remote.run
        self.binding = SimpleNamespace(account="synthetic-account")
        self.job = "4"*32
        self.probe = q.Probe(self.remote, self.job)
        self.directory = self.dest / q.probe_prefix(self.job)
        self.patch = patch.object(q, "DirectRead", return_value=self.remote)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_prepare_resume_and_cleanup(self):
        self.assertEqual(q.probe_prepare(self.binding, self.job, self.state, authorized=True), "STAGED")
        self.assertEqual(self.probe.listed(), {"stage.partial"})
        receipt = self.state / self.job / "receipt.json"
        self.assertEqual(json.loads(receipt.read_bytes())["status"], "STAGED")
        self.assertEqual(q.probe_resume(self.binding, self.job, self.state, authorized=True), "PASS")
        self.assertFalse(self.directory.exists())
        self.assertEqual(q.probe_resume(self.binding, self.job, self.state, authorized=True), "PASS")

    def test_no_authorization(self):
        with self.assertRaises(ValueError):
            q.probe_prepare(self.binding, self.job, self.state)
        self.assertFalse(self.directory.exists())

    def test_existing_empty_namespace_blocks(self):
        self.directory.mkdir()
        with self.assertRaises(ValueError):
            q.probe_prepare(self.binding, self.job, self.state, authorized=True)
        self.assertTrue(self.directory.is_dir())

    def test_unknown_object_preserved(self):
        q.probe_prepare(self.binding, self.job, self.state, authorized=True)
        manual = self.directory / "unrelated.bin"
        manual.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            q.probe_resume(self.binding, self.job, self.state, authorized=True)
        self.assertEqual(manual.read_bytes(), b"keep")

    def test_resume_after_move_before_checkpoint(self):
        q.probe_prepare(self.binding, self.job, self.state, authorized=True)
        self.probe.move("stage.partial")
        self.assertEqual(q.probe_resume(self.binding, self.job, self.state, authorized=True), "PASS")
        self.assertFalse(self.directory.exists())

    def test_rclone_ignore_existing_hardening(self):
        # Regression for observed rclone 1.60.1 single-file overwrite.
        a = self.root / "local.bin"
        a.write_bytes(b"new")
        existing = self.dest / "existing.bin"
        existing.write_bytes(b"old")
        self.remote.upload(a, "existing.bin")
        self.assertEqual(existing.read_bytes(), b"old")
        incoming = self.dest / "incoming.bin"
        incoming.write_bytes(b"new")
        self.remote.promote("incoming.bin", "existing.bin")
        self.assertEqual(existing.read_bytes(), b"old")
        self.assertEqual(incoming.read_bytes(), b"new")

    def test_remote_inventory_reality(self):
        for folder in q.nav.ROOTS:
            (self.dest / folder).mkdir()
        f = self.dest / "roms/gba"
        f.mkdir()
        (f / "fixture.gba").write_bytes(b"fake")
        (f / ".ignored.gba").write_bytes(b"fake")
        self.assertEqual(q.direct_inventory(self.remote), {"roms/gba/fixture.gba": 4})


if __name__ == "__main__":
    unittest.main()
