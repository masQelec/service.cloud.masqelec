"""Private configuration delivery only. No OAuth, remote or device exercise."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from lib import gaming_slot3_delivery as delivery

PROFILE = b"""[gaming]
type = onedrive
drive_type = personal
drive_id = fixture-gaming
root_folder_id = fixture-root
client_id = fixture-app
access_scopes = Files.Read offline_access
token = {"access_token": "fixture-access", "refresh_token": "fixture-refresh"}
"""
CRYPT = b"[gaming_crypt]\npassword = fixture-key\npassword2 = fixture-salt\n"
MEDIA = tuple(f"[media]\ntype = onedrive\ndrive_type = personal\ndrive_id = media-{n}\n".encode() for n in (1, 2))
IDENTITY = ("fixture-gaming", "fixture-root", "fixture-app")
KEY = bytes(range(32))


class Slot3DeliveryTests(unittest.TestCase):
    def seal(self, profile=PROFILE, revision=1, **overrides):
        options = dict(device="test-client", revision=revision, identity=IDENTITY, media_configs=MEDIA,
                       secret_key=KEY, attested_sha256=hashlib.sha256(profile).hexdigest(),
                       master_authorized=True)
        return delivery.seal_reader(profile, CRYPT, **(options | overrides))

    def test_denies_writer_profile_and_unattested_publisher(self):
        for profile in (PROFILE.replace(b"Files.Read ", b"Files.ReadWrite "),
                        PROFILE.replace(b"fixture-root", b"other-root"),
                        PROFILE.replace(b'"access_token"', b'"scope": "Files.ReadWrite", "access_token"')):
            with self.assertRaises(ValueError):
                self.seal(profile)
        with self.assertRaises(ValueError):
            self.seal(attested_sha256="0" * 64)
        with self.assertRaises(PermissionError):
            self.seal(master_authorized=False)

    def test_private_stage_is_atomic_and_rejects_replay(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "stage"
            folder.mkdir(mode=0o700)
            original = self.seal(revision=1)
            receiver = Mock(return_value=original)
            allowed = Mock(return_value=True)
            params = dict(device="test-client", identity=IDENTITY, media_configs=MEDIA, secret_key=KEY,
                          authorized=allowed, staging_dir=folder, enabled=True)
            self.assertEqual(delivery.stage_reader(receiver, **params), "STAGED")
            receiver.assert_called_once_with("gaming/config/slot3/test-client.mqc2", delivery.MAX_ENVELOPE)
            target = folder / delivery.STAGED
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(delivery.stage_reader(receiver, **params), "UNCHANGED")
            second = self.seal(revision=2)
            receiver.return_value = second
            self.assertEqual(delivery.stage_reader(receiver, **params), "STAGED")
            receiver.return_value = original
            self.assertEqual(delivery.stage_reader(receiver, **params), "BLOCKED_REVISION")
            receiver.return_value = self.seal(revision=3, device="another-client")
            with self.assertRaises(ValueError):
                delivery.stage_reader(receiver, **params)
            self.assertEqual(target.read_bytes(), second)

    def test_gate_is_checked_before_transport_and_commit(self):
        with tempfile.TemporaryDirectory() as work:
            stage = Path(work) / "stage"
            stage.mkdir(mode=0o700)
            receive = Mock(return_value=self.seal())
            params = dict(device="test-client", identity=IDENTITY, media_configs=MEDIA, secret_key=KEY,
                          staging_dir=stage, enabled=True)
            self.assertEqual(delivery.stage_reader(receive, authorized=lambda _: False, **params), "BLOCKED_DEVICE")
            receive.assert_not_called()
            self.assertEqual(delivery.stage_reader(receive, authorized=Mock(side_effect=[True, False]),
                                                   **params), "BLOCKED_DEVICE")
            self.assertFalse((stage / delivery.STAGED).exists())
