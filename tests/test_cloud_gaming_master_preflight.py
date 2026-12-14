"""Private comparisons using only synthetic inputs."""
from pathlib import Path
import tempfile
import unittest

from tools import cloud_gaming_master_preflight as probe


class PrivateMasterPreflightTests(unittest.TestCase):
    def media(self, directory, index, drive, names="off"):
        source = directory / f"account{index}.conf"
        source.write_text(f"[one{index}]\ntype=onedrive\ndrive_id={drive}\ndrive_type=personal\n"
                          f"token=SYNTHETIC\n[users_library_{index}]\ntype=crypt\nremote=one{index}:library\n"
                          f"filename_encryption={names}\npassword=SYNTHETIC-WRAPPER\n")
        source.chmod(0o600)
        return probe.private_ini(source)

    def test_compare_reports_only_compatibility_and_detects_duplicate(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            accounts = [self.media(directory, 1, "media-1"), self.media(directory, 2, "media-2", names="standard")]
            nonce = b"x" * 32
            result = probe.compare_media(accounts, nonce, probe.identity_tag(nonce, "media-2"))
            self.assertFalse(result["gaming_identity_unique"])
            self.assertTrue(result["media_identities_distinct"])
            self.assertTrue(result["crypt"][0]["filename_encryption_off"])
            self.assertFalse(result["crypt"][1]["filename_encryption_off"])
            self.assertIsNone(result["crypt"][0]["directory_name_encryption_matches"])
            self.assertNotIn("media-2", str(result))
            self.assertNotIn("SYNTHETIC", str(result))
            other = probe.compare_media(accounts, nonce, probe.identity_tag(nonce, "news"))
            self.assertTrue(other["gaming_identity_unique"])

    def test_private_input_refuses_symbolic_link(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.media(directory, 1, "private")
            link = directory / "link"
            link.symlink_to(directory / "account1.conf")
            with self.assertRaises(OSError):
                probe.private_ini(link)

    def test_only_allowlisted_results_cross_to_evidence(self):
        output = probe.sanitize({"master_role": True, "token": "private",
                                 "accounts": {"gaming_identity_unique": True, "drive_id": "private"},
                                 "tvheadend_activity": "private", "version_rclone": "v1.2\nprivate"})
        self.assertNotIn("private", str(output))
        self.assertTrue(output["accounts"]["gaming_identity_unique"])
        self.assertEqual(output["tvheadend_activity"], "UNVERIFIED")
