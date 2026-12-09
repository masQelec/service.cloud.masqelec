import hashlib
import io
import zipfile
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import pvr_hts_update as update
from lib.tvheadend_platform import Platform


class PvrHtsUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        self.active = home / "addons/pvr.hts"
        self.root = home / "state"
        self.device = Platform("Amlogic-ng.arm", "Amlogic-ng", "arm", "21.3.3",
                               "21.3.3-Omega_lab", 32, 40)
        self.make_addon(self.active, "21.2.6.1")
        self.make_addon(self.root / "candidate", update.TARGET_VERSION)
        self.root.chmod(0o700)

    @staticmethod
    def make_addon(folder, version):
        folder.mkdir(parents=True)
        (folder / "addon.xml").write_text(f'<addon id="pvr.hts" version="{version}"/>')

    def test_exact_firmware_build_and_target(self):
        entry = dict(build=self.device.coreelec_build, version=update.TARGET_VERSION,
                     sha256="a" * 64, size=1)
        raw = json.dumps(dict(schema=1, targets={self.device.target: entry}))
        self.assertEqual(update.load_release(raw, self.device), entry)
        self.assertIsNone(update.load_release(raw.replace("Omega_lab", "Omega_other"), self.device))
        self.assertIsNone(update.load_release(raw.replace(self.device.target, "Amlogic-ne.aarch64"), self.device))

    def test_numeric_version_order(self):
        self.assertEqual(update.compare("21.2.6.2.1", "21.2.6.1"), 1)
        self.assertEqual(update.compare("21.2.10.1", "21.2.6.2.1"), 1)

    def test_boot_exchange_and_unconfirmed_rollback(self):
        tx = update.manager(self.active, self.root)
        (self.root / "build").write_text(self.device.coreelec_build)
        tx.prepare()
        with patch.object(update, "ROOT", self.root), patch.object(update, "manager", return_value=tx), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update.policy, "ensure_offline_policy") as protect, \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            self.assertEqual(update.boot_recover(), "SWAPPED")
            self.assertEqual(protect.call_args.kwargs["addon_id"], update.ADDON_ID)
            self.assertEqual(update.identify(self.active)["version"], update.TARGET_VERSION)
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")

    def test_missing_boot_protection_prevents_staging(self):
        with patch.object(update, "ROOT", self.root), patch.object(update, "ACTIVE", self.active), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update, "manager", return_value=update.manager(self.active, self.root)), \
                patch.object(update.boot_policy, "policy_ready", return_value=False), \
                patch.object(update.transfer, "_transfer") as transfer:
            self.assertEqual(update.run("21", "", None, None), "DEFERRED_BOOT_PROTECTION")
            transfer.assert_not_called()

    def test_activity_prevents_staging(self):
        with patch.object(update, "ROOT", self.root), patch.object(update, "ACTIVE", self.active), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update, "manager", return_value=update.manager(self.active, self.root)), \
                patch.object(update, "protected", return_value=True), \
                patch.object(update.boot_policy, "policy_ready", return_value=True), \
                patch.object(update, "runtime_addon", return_value={"enabled": True, "version": "21.2.6.1"}), \
                patch.object(update.activity, "check_activity", return_value=type("Activity", (), {"allowed": False})()), \
                patch.object(update.transfer, "_transfer") as transfer:
            self.assertEqual(update.run("21", "", None, None), "DEFERRED_ACTIVITY")
            transfer.assert_not_called()

    def test_stage_validated_package_and_reject_wrong_digest(self):
        state = self.root.with_name("pending")
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("pvr.hts/addon.xml",
                             f'<addon id="pvr.hts" version="{update.TARGET_VERSION}">'
                             '<extension point="kodi.pvrclient" library_linux="pvr.hts.so.21.2.6.2"/>'
                             '</addon>')
            header = bytearray(64)
            header[:7] = b"\x7fELF\x01\x01\x01"
            header[16] = 3
            header[18] = 40
            archive.writestr("pvr.hts/" + update.LIBRARY, header)
        artifact = data.getvalue()
        entry = dict(build=self.device.coreelec_build, version=update.TARGET_VERSION,
                     sha256="0" * 64, size=len(artifact))

        def transfer(url, sink, *_args, **_kwargs):
            payload = (json.dumps(dict(schema=1, targets={self.device.target: entry})).encode()
                       if url.endswith("/manifest.json") else artifact)
            sink(payload)

        def run():
            return update.run("21", update.transfer.cloud.raw_base_for_branch("21"), None, None)

        with patch.object(update, "ROOT", state), patch.object(update, "ACTIVE", self.active), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update, "protected", return_value=True), \
                patch.object(update.boot_policy, "policy_ready", return_value=True), \
                patch.object(update, "runtime_addon", return_value={"enabled": True, "version": "21.2.6.1"}), \
                patch.object(update.activity, "check_activity", return_value=type("Activity", (), {"allowed": True})()), \
                patch.object(update.transfer, "_transfer", side_effect=transfer):
            with self.assertRaisesRegex(ValueError, "PVR_HTS_SHA256_MISMATCH"):
                run()
            self.assertFalse(state.exists())
            entry["sha256"] = hashlib.sha256(artifact).hexdigest()
            self.assertEqual(run(), "STAGED_FOR_BOOT")
            self.assertEqual(update.manager(self.active, state).inspect()["state"], "PREPARED")
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")

    def test_firmware_change_after_staging_blocks_install_and_policy(self):
        tx = update.manager(self.active, self.root)
        (self.root / "build").write_text("21.3.3-Omega_other")
        tx.prepare()
        with patch.object(update, "ROOT", self.root), patch.object(update, "manager", return_value=tx), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update.policy, "ensure_offline_policy") as protect, \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            protect.assert_not_called()
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")

    def test_interrupted_exchange_recovers_without_overwriting_old_addon(self):
        tx = update.manager(self.active, self.root)
        (self.root / "build").write_text(self.device.coreelec_build)
        tx.prepare()
        with patch.object(update, "ROOT", self.root), patch.object(update, "manager", return_value=tx), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update.policy, "ensure_offline_policy"), \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            with patch.object(update.transaction, "atomic_exchange", side_effect=OSError("test I/O fault")):
                with self.assertRaises(OSError):
                    update.boot_recover()
            self.assertEqual(tx.inspect()["state"], "SWAPPING")
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")

    def test_supported_upgrade_sources_reach_activity_gate(self):
        for installed in ("21.2.6.1", "21.2.6.2.1", "21.3.0"):
            with self.subTest(installed=installed):
                (self.active / "addon.xml").write_text(
                    f'<addon id="pvr.hts" version="{installed}"/>'
                )
                with patch.object(update, "ROOT", self.root), patch.object(update, "ACTIVE", self.active), \
                        patch.object(update.platform, "detect", return_value=self.device), \
                        patch.object(update.boot_policy, "policy_ready", return_value=True), \
                        patch.object(update, "runtime_addon", return_value={"enabled": True, "version": installed}), \
                        patch.object(update.activity, "check_activity", return_value=type("Activity", (), {"allowed": False})()), \
                        patch.object(update.transfer, "_transfer") as transfer:
                    self.assertEqual(update.run("21", "", None, None), "DEFERRED_ACTIVITY")
                    transfer.assert_not_called()

    def test_interrupted_legacy_transaction_rolls_back_before_new_upgrade(self):
        old_root = self.root.with_name("previous")
        self.make_addon(old_root / "candidate", "21.2.6.2.1")
        old_root.chmod(0o700)
        prior = update.manager(self.active, old_root)
        prior.prepare()
        prior.swap(lambda: True)
        with patch.object(update, "PREVIOUS_ROOT", old_root), \
                patch.object(update, "ACTIVE", self.active), \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            self.assertTrue(update.recover_previous())
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")
            self.assertFalse(update.recover_previous())


    def test_rolled_back_2130_journal_does_not_block_new_active_identity(self):
        older = self.root.with_name("previous")
        old_root = older.with_name(older.name + "-21.3.0")
        self.make_addon(old_root / "candidate", "21.3.0")
        old_root.chmod(0o700)
        prior = update.manager(self.active, old_root)
        prior.prepare()
        prior.swap(lambda: True)
        with patch.object(update, "PREVIOUS_ROOT", older), \
                patch.object(update, "ACTIVE", self.active), \
                patch.object(update, "ROOT", self.root), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            self.assertEqual(update.run("21", "", None, None),
                             "DEFERRED_PREVIOUS_PVR_HTS_TRANSACTION")
            self.assertEqual(update.boot_recover(), "PREVIOUS_ROLLED_BACK")
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")
            update.manager().prepare()
            update.manager().swap(lambda: True)
            self.assertFalse(update.pending_previous(old_root))
            self.assertEqual(update.identify(self.active)["version"], update.TARGET_VERSION)
