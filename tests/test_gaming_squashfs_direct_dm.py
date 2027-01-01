"""R01-O4: direct DM table and strictly owned LOOP lifecycle."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import subprocess

from lib import gaming_squashfs_verity as dv, gaming_squashfs_volume as volumes
from lib import gaming_squashfs_runtime as runtime, quiesce as q


class DirectDM(unittest.TestCase):
    def parameters(self):
        return dict(format=1, algorithm="sha256", data_block_bytes=4096,
                    hash_block_bytes=4096, data_blocks=1024, hash_offset_bytes=4096,
                    tree_bytes=40960, tree_sha256="a"*64, root_hash="b"*64, salt="c"*64)

    def test_exact_physical_geometry(self):
        v = self.parameters()
        table = dv.direct_table(v, "7:8", "7:16")
        self.assertEqual(table, "0 8192 verity 1 7:8 7:16 4096 4096 1024 1 sha256 "
                         + "b"*64 + " " + "c"*64)
        dv.table_check(table, v, "/image", "/tree",
                       {"7:8": "/image", "7:16": "/tree"}.get, lambda _: True)

    def test_reject_injection_and_invalid_geometry(self):
        v = self.parameters()
        for data, tree in (("7:8", "7:8"), ("7:8 1 ignore_corruption", "7:16"),
                           ("/dev/loop1", "7:16"), ("7:8", "7:16\n0 0 error")):
            with self.assertRaises(ValueError):
                dv.direct_table(v, data, tree)
        for key, value in (("root_hash", "bad"), ("salt", "x"*64),
                           ("hash_offset_bytes", 0), ("format", 0), ("data_blocks", True)):
            with self.assertRaises(ValueError):
                dv.direct_table(dict(v, **{key: value}), "7:8", "7:16")

    def test_module_autoload_only_when_needed(self):
        with patch.object(volumes, "run", return_value="verity v1.4.0"), \
             patch.object(volumes.subprocess, "run") as cmd:
            volumes.ensure_verity()
            cmd.assert_not_called()
        with patch.object(volumes, "run", side_effect=["linear v1.3.0", "verity v1.4.0"]), \
             patch.object(volumes.subprocess, "run") as cmd:
            volumes.ensure_verity()
            cmd.assert_called_once_with(["modprobe", "dm_verity"], check=True)
        with patch.object(volumes, "run", return_value="linear v1.3.0"), \
             patch.object(volumes.subprocess, "run"):
            with self.assertRaisesRegex(ValueError, "VERITY_UNAVAILABLE"):
                volumes.ensure_verity()
        self.assertNotIn("veritysetup", runtime.TOOLS)

    def test_recovery_requires_matching_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            record = {"token": "a"*32, "image": "/remote/image"}
            data = work/"loop1/loop/backing_file"
            data.parent.mkdir(parents=True)
            data.write_text(record["image"]+"\n")
            with patch.object(Path, "glob", return_value=[data]), \
                 patch.object(volumes, "detach_loop") as detach:
                with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
                    volumes.recover_data_loop(work, record)
                detach.assert_not_called()
                volumes.data_receipt(work, record, "/dev/loop2", "7:16")
                with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
                    volumes.recover_data_loop(work, record)
                detach.assert_not_called()
                volumes.data_receipt(work, record, "/dev/loop1", "7:8")
                volumes.recover_data_loop(work, record)
                detach.assert_called_once_with("/dev/loop1", "7:8", record["image"])
                data.write_text("/unrelated")
                detach.reset_mock()
                volumes.recover_data_loop(work, record)
                detach.assert_not_called()

    def test_ambiguous_loops_never_detach(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            record = {"token": "a"*32, "image": "/remote/image"}
            paths = [work/f"loop{i}/loop/backing_file" for i in (1,2)]
            for data in paths:
                data.parent.mkdir(parents=True)
                data.write_text(record["image"])
            volumes.data_receipt(work, record, "/dev/loop1", "7:8")
            with patch.object(Path, "glob", return_value=paths), \
                 patch.object(volumes, "detach_loop") as detach:
                with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
                    volumes.recover_data_loop(work, record)
                detach.assert_not_called()

    def test_detach_refuses_replaced_or_busy_device(self):
        with patch.object(volumes, "loop_number", return_value="7:16"), \
             patch.object(volumes.subprocess, "run") as cmd:
            with self.assertRaisesRegex(ValueError, "LOOP_CHANGED"):
                volumes.detach_loop("/dev/loop1", "7:8", "/remote/image")
            cmd.assert_not_called()
        with patch.object(volumes, "loop_number", return_value="7:8"), \
             patch.object(Path, "iterdir", return_value=iter([Path("dm-0")])), \
             patch.object(volumes.subprocess, "run") as cmd:
            with self.assertRaisesRegex(ValueError, "LOOP_BUSY"):
                volumes.detach_loop("/dev/loop1", "7:8", "/remote/image")
            cmd.assert_not_called()

    def test_deferred_kernel_cleanup_bounded(self):
        with patch.object(volumes, "absent", side_effect=[False, False, True]), \
             patch.object(volumes.time, "sleep") as pause:
            self.assertTrue(volumes.wait_absent({}))
            self.assertEqual(pause.call_count, 2)

    def test_create_failure_retires_both_owned_loops(self):
        from lib import gaming_squashfs_adaptive as adaptive, native_port_manifest as native
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root/"tree"
            v = self.parameters()
            tree.write_bytes(b"h"*v["tree_bytes"])
            v["tree_sha256"] = native.sha(tree.read_bytes())
            work = root/"private"
            image = root/"image"
            record = adaptive.reservation_record("a"*32, "b"*64, 4194304,
                                                 8388608, 0, str(image))
            record["work"] = str(work)
            record["mapper"] = "masqelec-o4-test-"+root.name
            with patch.object(adaptive, "validate_record"), \
                 patch.object(volumes, "remote_check", return_value=()), \
                 patch.object(volumes, "ensure_verity"), \
                 patch.object(volumes, "run", side_effect=["/dev/loop2", "/dev/loop1"]), \
                 patch.object(volumes, "loop_number", side_effect=["7:16", "7:8"]), \
                 patch.object(volumes, "detach_loop") as detach, \
                 patch.object(volumes, "wait_absent", return_value=True), \
                 patch.object(volumes.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "dmsetup")) as cmd:
                with self.assertRaises(subprocess.CalledProcessError):
                    with volumes.volume(v, root, image, (), root, record, tree, floor=0):
                        self.fail("unexpected admission")
                cmd.assert_called_once_with(["dmsetup", "create", record["mapper"], "--readonly",
                    "--table", dv.direct_table(v, "7:8", "7:16")], check=True)
                self.assertEqual([x.args for x in detach.call_args_list],
                                 [("/dev/loop1", "7:8", image),
                                  ("/dev/loop2", "7:16", work/"hash.verity")])
                self.assertFalse(work.exists())
