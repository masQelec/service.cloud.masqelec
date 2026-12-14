"""Directed checks for the C07-A3 slot-only activation utility."""
from pathlib import Path
import re
import tempfile
import unittest

from tools import cloud_gaming_master_activation as activation


def media(index, drive):
    return (f"[one{index}]\ntype=onedrive\ndrive_id={drive}\ndrive_type=personal\n"
            f"[users_library_{index}]\ntype=crypt\nremote=one{index}:library\n"
            "filename_encryption=off\ndirectory_name_encryption=false\n"
            f"password=synthetic-media-{index}\n").encode()


class GamingActivationTests(unittest.TestCase):
    def test_validate_separates_oauth_and_rejects_duplicate_media_id(self):
        account = (b"[gaming]\ntype=onedrive\ndrive_type=personal\ndrive_id=game\n"
                   b'token={"refresh_token":"synthetic"}\n'
                   b"[gaming_crypt]\ntype=crypt\nremote=gaming:\n"
                   b"filename_encryption=off\ndirectory_name_encryption=false\n")
        keys = b"[gaming_crypt]\npassword=synthetic-key\npassword2=synthetic-salt\n"
        self.assertEqual(set(activation.validate_pair(account, keys, (media(1, "one"), media(2, "two")))),
                         {"RCLONE_CONFIG_GAMING_CRYPT_PASSWORD", "RCLONE_CONFIG_GAMING_CRYPT_PASSWORD2"})
        with self.assertRaises(activation.TrialError):
            activation.validate_pair(account, keys, (media(1, "game"), media(2, "two")))

    def test_install_new_refuses_replace_or_follow(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account3.conf"
            untouched = path.with_name("account1.conf")
            untouched.write_bytes(b"untouched")
            created = []
            path.symlink_to(untouched)
            with self.assertRaises(FileExistsError):
                activation.install_new(path, b"wrong", 0o600, created)
            self.assertEqual(untouched.read_bytes(), b"untouched")
            self.assertEqual(created, [])
            path.unlink()
            activation.install_new(path, b"new", 0o600, created)
            with self.assertRaises(FileExistsError):
                activation.install_new(path, b"replace", 0o600, created)
            self.assertEqual(created, [path])
            self.assertEqual(path.read_bytes(), b"new")

    def test_provider_errors_are_reduced_to_allowlisted_labels(self):
        self.assertEqual(activation.process_failure(b"403 Forbidden with confidential path"),
                         "REMOTE_WRITE_ACCESS_DENIED")
        self.assertEqual(activation.process_failure(b"invalid_grant with synthetic private token"),
                         "OAUTH_AUTH_FAILURE")
        self.assertEqual(activation.process_failure(b"unrecognized secret"), "SUBPROCESS_FAILED")
        self.assertEqual(activation.process_failure(b"Failed to upload: unauthenticated"),
                         "OAUTH_AUTH_FAILURE")
        self.assertEqual(activation.RcloneError(b"failed upload: unauthenticated sensitive-value").terms,
                         ["failed", "upload", "unauthenticated"])

    def test_instance_matches_slot_and_has_no_install_section(self):
        path = (Path(activation.__file__).resolve().parents[1]
                / "service.cloud.masqelec/lab" / activation.UNIT_NAME)
        text = path.read_text().replace("\\\n", " ")
        command = re.search(r"^ExecStart=/usr/bin/python3 -EBs -c '(.*)'$", text, re.M).group(1)
        compile(command, "ExecStart", "exec")
        self.assertIn("Type=notify", text)
        self.assertNotIn("[Install]", text)
        self.assertIn('"--read-only"', command)
        self.assertIn('"gaming_crypt:"', command)
