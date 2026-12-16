from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_mount_view as view
from lib import gaming_slot3_runtime as slot
from lib import gaming_slot3_sync as sync
from lib import rclone_runtime_update as rt


MEDIA = tuple(f"[media]\ntype = onedrive\ndrive_type = personal\ndrive_id = {i}\n".encode()
              for i in ("m1", "m2"))
ACCOUNT = b"""[gaming_1]
type = onedrive
drive_type = personal
drive_id = gaming
access_scopes = Files.Read offline_access
token = {"access_token": "fixture", "refresh_token": "fixture"}

[users_gaming_1]
type = crypt
remote = gaming_1:
filename_encryption = off
directory_name_encryption = false
password = fixture-a
password2 = fixture-b
"""


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.binary = self.root / "rclone"
        self.binary.write_bytes(b"old")
        self.binary.chmod(0o755)
        (self.root / "enable").write_bytes(b"NG\n")
        (self.root / "enable").chmod(0o600)
        self.calls = []
        self.mock(rt, "qualified_ng", True)
        self.mock(rt.rollout, "mode", "active")
        self.mock(rt, "active", False)
        self.mock(rt, "media_healthy", True)
        self.mock(rt.view, "observe", view.Observation("ABSENT"))
        self.mock(rt.view, "read_mountinfo", "")
        self.mock(rt, "stage", self.root / rt.GENERATION)
        self.stop = self.mock(rt, "stop_media")
        self.start = self.mock(rt, "start_media")

    def mock(self, module, name, result=None):
        patcher = patch.object(module, name, return_value=result)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def tick(self, idle=True):
        return rt.tick(lambda: idle, root=self.root, binary=self.binary)

    def test_idle_protection(self):
        self.assertEqual(self.tick(False), "DEFERRED_ACTIVITY")
        self.stop.assert_not_called()
        self.assertIsNone(rt.state(self.root))

    def test_ne_never_stages_or_switches(self):
        rt.qualified_ng.return_value = False
        self.assertEqual(self.tick(), "UNQUALIFIED")
        rt.stage.assert_not_called()
        self.stop.assert_not_called()

    def test_activation_and_rollback_preserve_live_config(self):
        self.assertEqual(self.tick(), "ACTIVE")
        self.assertEqual(self.binary.read_bytes(), rt.launcher(self.root / rt.GENERATION))
        self.start.assert_called_once_with(self.root / rt.GENERATION / "rclone")
        token = self.root / "account3.conf"
        token.write_bytes(b"new-token")
        (self.root / "rollback").write_bytes(b"NG\n")
        (self.root / "rollback").chmod(0o600)
        self.assertEqual(self.tick(), "ROLLED_BACK")
        self.assertEqual(token.read_bytes(), b"new-token")
        self.assertEqual(self.binary.read_bytes(), b"old")
        self.assertEqual(self.tick(), "DISABLED")

    def test_failed_candidate_mount_rolls_back(self):
        self.start.side_effect = [RuntimeError(), None]
        self.assertEqual(self.tick(), "ROLLED_BACK")
        self.assertEqual(self.binary.read_bytes(), b"old")

    def test_interruption_after_entry_swap_recovers_on_next_tick(self):
        self.start.side_effect = [KeyboardInterrupt(), None]
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.assertEqual(rt.state(self.root), "switching")
        self.assertEqual(self.tick(False), "DEFERRED_ACTIVITY")
        self.assertEqual(self.tick(), "ROLLED_BACK")
        self.assertEqual(self.binary.read_bytes(), b"old")


class GamingEnrollmentTests(unittest.TestCase):
    def test_profile_bound_to_identity_and_crypt_but_not_token(self):
        expected = slot.fingerprint(ACCOUNT, MEDIA)
        changed = ACCOUNT.replace(b'"refresh_token": "fixture"', b'"refresh_token": "rotated"')
        self.assertEqual(expected, slot.fingerprint(changed, MEDIA))
        with self.assertRaises(ValueError):
            slot.fingerprint(ACCOUNT.replace(b"drive_id = gaming", b"drive_id = m1"), MEDIA)
        with self.assertRaises(ValueError):
            slot.fingerprint(ACCOUNT.replace(b"remote = gaming_1:", b"remote = media:"), MEDIA)

    def test_first_boot_without_account_or_client_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "runtime"
            profile = root / "gaming"
            account = Path(folder) / "account3.conf"
            expected = slot.fingerprint(ACCOUNT, MEDIA)
            with (patch.object(sync, "ROOT", root), patch.object(sync, "PROFILE", profile),
                  patch.object(sync, "RECEIPT", profile / "revision"),
                  patch.object(sync, "PENDING", profile / "pending"),
                  patch.object(sync, "fetch", return_value=(1, ACCOUNT, expected)),
                  patch.object(slot, "PROFILE", profile), patch.object(slot, "ACCOUNT", account),
                  patch.object(slot, "native_lock", tempfile.TemporaryDirectory),
                  patch.object(slot, "probe", return_value="ok")):
                self.assertTrue(sync.enable_client(slot.fingerprint, MEDIA))
                self.assertEqual(slot.recover_client(MEDIA, lambda: True), "RECOVERED_GAMING_AUTH")
                self.assertEqual(account.read_bytes(), ACCOUNT)
                self.assertEqual(account.stat().st_mode & 0o777, 0o600)
                self.assertIsNone(sync.receive())
                self.assertFalse(sync.enable_client(slot.fingerprint, MEDIA))

    def test_interruption_after_account_install_keeps_rotated_token(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder)
            pending, revision = profile / "pending", profile / "revision"
            account = profile / "account3.conf"
            replace = sync.journal._replace_private

            def crash(path, content):
                if path == revision:
                    raise KeyboardInterrupt
                return replace(path, content)

            with (patch.object(sync, "PENDING", pending), patch.object(sync, "RECEIPT", revision)):
                with patch.object(sync.journal, "_replace_private", side_effect=crash):
                    with self.assertRaises(KeyboardInterrupt):
                        sync.apply(1, ACCOUNT, account)
                self.assertTrue(pending.exists())
                sync.finish_pending(account)
                self.assertEqual(account.read_bytes(), ACCOUNT)
                self.assertEqual(sync.applied_revision(), 1)
                self.assertFalse(pending.exists())

    def test_read_only_unified_bind(self):
        def row(index, target, flags="ro"):
            return f"{index} 1 0:7 / {target} {flags} - fuse.rclone users_gaming_1: ro\n"

        raw = row(10, slot.plan.GAMING_ROOT) + row(11, view.VIEW)
        self.assertEqual(view.observe(raw, mode="unified").state, "VIEW_PRESENT_RO_UNVERIFIED")
        self.assertEqual(view.observe(raw + row(12, view.VIEW, "rw"), mode="unified").state,
                         "BLOCKED_TOPOLOGY")

    def test_publisher_requires_reader_grant(self):
        sync.verify_grant(ACCOUNT)
        broad = ACCOUNT.replace(b"Files.Read offline_access", b"Files.ReadWrite offline_access")
        with self.assertRaises(PermissionError):
            sync.verify_grant(broad)

    def test_private_tls_transfer_and_certificate_pin(self):
        import hashlib
        import json
        import ssl
        import subprocess
        import time

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cert, key = root / "tls.crt", root / "tls.key"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-subj", "/CN=r46-test", "-days", "1",
                            "-keyout", str(key), "-out", str(cert)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            (root / "publish").write_bytes(b"NG\n")
            (root / "publish").chmod(0o600)
            der = ssl.PEM_cert_to_DER_cert(cert.read_text())
            pin = hashlib.sha256(der).hexdigest()
            profile = slot.fingerprint(ACCOUNT, MEDIA)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            with patch.object(sync, "PORT", 0):
                server = sync.Publisher("127.0.0.1", "lo", pin, context)
            self.addCleanup(server.close)
            server.snapshot = (time.monotonic() + 10, (json.dumps({
                "kind": sync.KIND, "profile": profile, "revision": 7,
                "account": ACCOUNT.decode()}) + "\n").encode())
            info = {"address": "127.0.0.1", "cert_sha256": pin, "profile": profile}
            with (patch.object(sync, "PORT", server.sock.getsockname()[1]),
                  patch.object(sync, "PROFILE", root),
                  patch.object(sync, "overlay", return_value=("private-network", "lo", ())),
                  patch.object(sync, "descriptor", return_value=info)):
                server.start()
                self.assertEqual(sync.fetch(), (7, ACCOUNT, profile))
                info["cert_sha256"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "certificate mismatch"):
                    sync.fetch()
