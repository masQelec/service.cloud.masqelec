import hashlib
import io
import zipfile
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from lib import pvr_hts_update as update
from lib.tvheadend_platform import Platform


FUTURE = "21.42.17"
LIBRARY = "pvr.hts.so.22.0"
BASE = update.transfer.cloud.raw_base_for_branch("21")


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
        self.make_addon(self.root / "candidate", FUTURE)
        self.root.chmod(0o700)
        self.factory = home / "factory/pvr.hts"
        self.factory.mkdir(parents=True)
        for folder in (self.active, self.factory):
            (folder / "addon.xml").write_text(self.metadata("21.2.6.1"))
            (folder / LIBRARY).write_bytes(self.elf())
        self.factory_sha = hashlib.sha256(self.elf()).hexdigest()
        self.base = BASE
        self.addCleanup(patch.stopall)
        patch.object(update, "FACTORY", self.factory).start()
        patch.object(update, "ACTIVE", self.active).start()
        patch.object(update, "ROOT", self.root).start()
        patch.object(update, "PREVIOUS_ROOT", self.root).start()
        patch.object(update.platform, "detect", return_value=self.device).start()
        patch.object(update.boot_install, "dynamic_loader_ready", return_value=True).start()

    @staticmethod
    def metadata(version, abi="8.3.0"):
        return (f'<addon id="pvr.hts" version="{version}"><requires>'
                f'<import addon="kodi.binary.instance.pvr" minversion="8.2.0" version="{abi}"/>'
                f'</requires><extension point="kodi.pvrclient" library_linux="{LIBRARY}"/></addon>')

    @staticmethod
    def elf(machine=40):
        header = bytearray(64)
        header[:7] = b"\x7fELF\x01\x01\x01"
        header[16] = 3
        header[18] = machine
        return bytes(header)

    def offer(self, artifact=b"1", version=FUTURE, target=None):
        target = target or self.device.target
        return {"schema": 1, "addon_id": "pvr.hts", "kodi_major": 21, "packages": [{
            "target": target, "version": version,
            "path": f"pvr/pvr.hts/{target}/pvr.hts-{version}.zip",
            "size": len(artifact), "sha256": hashlib.sha256(artifact).hexdigest(),
            "validated_builds": [{"version_id": self.device.coreelec_version,
                                  "build": self.device.coreelec_build,
                                  "factory_sha256": self.factory_sha}],
        }]}

    def distribution(self, version=FUTURE):
        return update.manifest.parse_manifest(json.dumps(self.offer(version=version)).encode(),
                                              21, addon_id=update.ADDON_ID)

    @staticmethod
    def make_addon(folder, version):
        folder.mkdir(parents=True)
        (folder / "addon.xml").write_text(f'<addon id="pvr.hts" version="{version}"/>')

    def test_factory_and_user_proven_by_real_process_mapping(self):
        factory = self.active.parent / "factory/pvr.hts"
        for root, installed in ((factory, "21.3.1"), (self.active, "21.3.0")):
            root.mkdir(parents=True, exist_ok=True)
            (root / "addon.xml").write_text(f'<addon id="pvr.hts" version="{installed}">'
                                           f'<extension point="kodi.pvrclient" library_linux="{LIBRARY}"/>'
                                           '</addon>')
            header = bytearray(256)
            header[:7] = b"\x7fELF\x01\x01\x01"
            header[16] = 3
            header[18] = 40
            (root / LIBRARY).write_bytes(header)
        for root, installed in ((factory, "21.3.1"), (self.active, "21.3.0")):
            command = ("import mmap,sys; f=open(sys.argv[1],'rb'); "
                       "m=mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ); "
                       "print('mapped',flush=True); sys.stdin.readline()")
            with subprocess.Popen([sys.executable, "-c", command, str(root / LIBRARY)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
                try:
                    self.assertEqual(process.stdout.readline().strip(), "mapped")
                    with patch.object(update, "FACTORY", factory), patch.object(update, "ACTIVE", self.active), \
                            patch.object(update.boot_policy, "kodi_processes", return_value=(process.pid,)), \
                            patch.object(update, "runtime_addon", return_value={"enabled": True, "version": installed}):
                        self.assertEqual(update.effective_installation(None, self.device)[:2], (root, installed))
                        with patch.object(update, "runtime_addon", return_value={"enabled": True, "version": "21.3.9"}):
                            if root == self.active:
                                with self.assertRaisesRegex(ValueError, "VERSION_CONTRADICTORY"):
                                    update.effective_installation(None, self.device)
                            else:
                                self.assertEqual(update.effective_installation(None, self.device)[:2],
                                                 (root, installed))
                finally:
                    process.stdin.write("\n")
                    process.stdin.flush()
                    process.wait(timeout=3)

    def test_equal_version_requires_authorized_binary(self):
        with patch.object(update, "effective_installation",
                          return_value=(self.factory, FUTURE, self.factory_sha)), \
                patch.object(update.transfer, "fetch_manifest", return_value=self.distribution(FUTURE)), \
                patch.object(update.boot_install, "dynamic_loader_ready", return_value=True), \
                patch.object(update.boot_policy, "policy_ready", return_value=True), \
                patch.object(update.activity, "check_activity", return_value=SimpleNamespace(allowed=True)), \
                patch.object(update.transfer, "_transfer") as transfer, \
                patch.object(update, "validate_zip", return_value=self.factory_sha):
            self.assertEqual(update.run("21", BASE, None, None), "UP_TO_DATE")
            transfer.assert_called_once()

    def test_exact_firmware_build_and_target(self):
        parsed = json.dumps(self.offer()).encode()
        for raw, compatible in ((parsed, True),
                                (parsed.replace(b"Omega_lab", b"Omega_other"), False),
                                (json.dumps(self.offer(target="Amlogic-ne.aarch64")).encode(), False)):
            distribution = update.manifest.parse_manifest(raw, 21, addon_id=update.ADDON_ID)
            self.assertEqual(update.manifest.select_audited_package(distribution, self.device) is not None, compatible)

    def test_numeric_version_order(self):
        self.assertEqual(update.compare("21.2.6.2.1", "21.2.6.1"), 1)
        self.assertEqual(update.compare("21.2.10.1", "21.2.6.2.1"), 1)

    def test_boot_exchange_and_unconfirmed_rollback(self):
        tx = update.manager(self.active, self.root)
        (self.root / "build").write_text(update.platform.boot_identity(self.device))
        tx.prepare()
        with patch.object(update, "ROOT", self.root), patch.object(update, "manager", return_value=tx), \
                patch.object(update.platform, "detect", return_value=self.device), \
                patch.object(update.policy, "ensure_offline_policy") as protect, \
                patch.object(update.boot_policy, "boot_context", return_value=True):
            self.assertEqual(update.boot_recover(), "SWAPPED")
            self.assertEqual(protect.call_args.kwargs["addon_id"], update.ADDON_ID)
            self.assertEqual(update.identify(self.active)["version"], FUTURE)
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            self.assertEqual(update.boot_recover(), "ROLLED_BACK")
            self.assertEqual(update.identify(self.active)["version"], "21.2.6.1")

    def test_protection_and_activity_prevent_download(self):
        for ready, idle, expected in ((False, True, "DEFERRED_BOOT_PROTECTION"),
                                      (True, False, "DEFERRED_ACTIVITY")):
            with patch.object(update, "effective_installation",
                              return_value=(self.active, "21.2.6.1", "hash")), \
                    patch.object(update.boot_policy, "policy_ready", return_value=ready), \
                    patch.object(update.activity, "check_activity", return_value=SimpleNamespace(allowed=idle)), \
                    patch.object(update.transfer, "fetch_manifest", return_value=self.distribution()), \
                    patch.object(update.transfer, "_transfer") as transfer:
                self.assertEqual(update.run("21", BASE, None, None), expected)
                transfer.assert_not_called()

    def test_future_versions_validate_stage_exchange_confirm_and_rollback(self):
        state = self.root.with_name("pending")
        for remote, error, machine, abi in ((FUTURE, "INTEGRITY", 40, "8.3.0"),
                                            (FUTURE, "ELF_MACHINE_MISMATCH", 183, "8.3.0"),
                                            (FUTURE, "KODI_ABI_MISMATCH", 40, "9.0.0"),
                                            (FUTURE, None, 40, "8.3.0"),
                                            ("21.42.18", None, 40, "8.3.0")):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as archive:
                archive.writestr("pvr.hts/addon.xml", self.metadata(remote, abi))
                archive.writestr("pvr.hts/" + LIBRARY, self.elf(machine))
            artifact = data.getvalue()
            entry = self.offer(artifact, version=remote)
            if error == "INTEGRITY":
                entry["packages"][0]["sha256"] = "0" * 64

            def transfer(url, sink, *_args, **_kwargs):
                sink(json.dumps(entry).encode() if url.endswith("/manifest-v2.json") else artifact)

            def effective(*args):
                return self.active, update.identify(self.active)["version"], hashlib.sha256((self.active / LIBRARY).read_bytes()).hexdigest()

            def run():
                return update.run("21", BASE, None, None)

            with patch.object(update, "ROOT", state), \
                    patch.object(update, "effective_installation", side_effect=effective), \
                    patch.object(update, "protected", return_value=True), \
                    patch.object(update.boot_policy, "policy_ready", return_value=True), \
                    patch.object(update.boot_policy, "boot_context", return_value=True), \
                    patch.object(update.policy, "ensure_offline_policy"), \
                    patch.object(update.kodi.KodiController, "_rpc",
                                 return_value={"available": True, "channels": [{}]}), \
                    patch.object(update.activity, "check_activity", return_value=SimpleNamespace(allowed=True)), \
                    patch.object(update.transfer, "_transfer", side_effect=transfer):
                old = effective()[1]
                if error:
                    with self.assertRaisesRegex((ValueError, RuntimeError), error):
                        run()
                    self.assertFalse(state.exists())
                    continue
                self.assertEqual(run(), "STAGED_FOR_BOOT")
                self.assertEqual(run(), "STAGED_FOR_BOOT")
                self.assertEqual(effective()[1], old)
                self.assertEqual(update.boot_recover(), "SWAPPED")
                self.assertEqual(effective()[1], remote)
                if remote == FUTURE:
                    self.assertEqual(run(), "UPDATED")
                    self.assertEqual(update.boot_recover(), "SWAPPED")
                    self.assertEqual(run(), "UP_TO_DATE")
                else:
                    self.assertEqual(update.boot_recover(), "ROLLED_BACK")
                    self.assertEqual(effective()[1], old)
                    self.assertEqual(run(), "FAILED_PACKAGE_BLOCKED")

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
        (self.root / "build").write_text(update.platform.boot_identity(self.device))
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

    def test_interrupted_legacy_transaction_rolls_back_before_new_upgrade(self):
        old_root = self.root.with_name("state-21.3.1")
        self.make_addon(old_root / "candidate", "21.2.6.2.1")
        old_root.chmod(0o700)
        prior = update.manager(self.active, old_root)
        prior.prepare()
        prior.swap(lambda: True)
        with patch.object(update, "PREVIOUS_ROOT", self.root), \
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
            self.assertEqual(update.identify(self.active)["version"], FUTURE)
