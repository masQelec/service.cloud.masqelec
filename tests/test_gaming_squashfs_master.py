import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import gaming_squashfs_runtime as sr, quiesce as q

SPEC = importlib.util.spec_from_file_location(
    "r01_master", Path(__file__).resolve().parents[1]/
    "service.cloud.masqelec/tools/gaming_squashfs_master.py")
master = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(master)


class Stage(unittest.TestCase):
    def test_stage_marker_last_and_never_overwrite_live_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root/"profile"
            profile.mkdir(mode=0o700)
            row = {"boot": "boot", "generation": "a"*64,
                   "manifest_digest": "b"*64, "descriptor_sha256": "c"*64}
            def prove(*_):
                self.assertIsNone(q.read_state(root, sr.PILOT))
                self.assertEqual((profile/sr.DIRECTORY/"descriptor.json").read_bytes(), b"descriptor")
                self.assertEqual((profile/sr.DIRECTORY/"hash.verity").read_bytes(), b"tree")
            with patch.object(q, "ROOT", root), patch.object(master.nav, "PROFILE", profile), \
                 patch.object(master, "safe"), patch.object(sr, "configured_profile", side_effect=prove):
                master.stage(row, b"descriptor", b"tree")
                self.assertEqual(q.read_state(root, sr.PILOT), row)
                self.assertEqual(q.read_state(profile/sr.DIRECTORY, sr.AUTHORIZATION),
                                 {k: row[k] for k in sr.AUTH_FIELDS})
                with self.assertRaisesRegex(ValueError, "PILOT_ALREADY_STAGED"):
                    master.stage(row, b"replacement", b"other")
                self.assertEqual((profile/sr.DIRECTORY/"descriptor.json").read_bytes(), b"descriptor")

    def test_failed_pin_never_creates_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root/"profile"
            profile.mkdir(mode=0o700)
            with patch.object(q, "ROOT", root), patch.object(master.nav, "PROFILE", profile), \
                 patch.object(sr, "configured_profile", side_effect=ValueError("SQUASHFS_DESCRIPTOR_PIN")):
                with self.assertRaisesRegex(ValueError, "DESCRIPTOR_PIN"):
                    master.stage({"boot": "boot"}, b"descriptor", b"tree")
                self.assertIsNone(q.read_state(root, sr.PILOT))
