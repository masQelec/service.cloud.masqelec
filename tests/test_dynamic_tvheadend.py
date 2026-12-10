import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import test_tvheadend_package as fixtures
from test_tvheadend_updater import FakeKodi, make_addon

from lib import tvheadend_package as package
from lib import tvheadend_platform as platform
from lib import tvheadend_transaction as tx
from lib import tvheadend_update_service as service
from lib import tvheadend_updater as updater


class DynamicTvheadendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.root = home / "update"
        self.active = home / "addons" / tx.ADDON_ID
        self.config = home / "userdata" / tx.ADDON_ID
        self.active.parent.mkdir()
        self.config.mkdir(parents=True)
        self.saved = self.config / "test.conf"
        self.saved.write_text("before")
        make_addon(self.active, "21.2.7")
        self.device = platform.detect_from_text(fixtures.MASTER)
        self.kodi = FakeKodi(self.active)
        self.activity = mock.Mock(return_value=True)
        self.health = mock.Mock(return_value={"health": "PASS"})
        self.worker = updater.TvheadendUpdater(
            self.active, self.config, self.root, self.kodi, lambda: False,
            self.health, self.activity, lambda: False, wait=lambda _: None,
        )
        self.downloads = []

    def offer(self, remote, *, machine=40, target=None, corrupt=False):
        target = target or self.device.target
        extras = []
        header = bytearray(64)
        header[:7] = b"\x7fELF\x01\x01\x01"
        header[16] = 3
        header[18] = machine
        for name, content in (("tv_grab_file", b"#!/bin/sh\nexit 0\n"), ("tvheadend", header)):
            info = zipfile.ZipInfo(f"{tx.ADDON_ID}/bin/{name}")
            info.create_system = 3
            info.external_attr = 0o100755 << 16
            extras.append((info, content))
        artifact = fixtures.make_zip(addon_version=remote, extras=extras, include_binary=False)
        data = {"schema": 1, "addon_id": tx.ADDON_ID, "kodi_major": 21, "packages": [{
            "target": target, "version": remote, "size": len(artifact),
            "path": f"pvr/tvheadend/{target}/{tx.ADDON_ID}-{remote}.zip",
            "sha256": "0" * 64 if corrupt else hashlib.sha256(artifact).hexdigest(),
            "validated_builds": [{"version_id": self.device.coreelec_version,
                                  "build": self.device.coreelec_build}],
        }]}

        def transfer(url, sink, *_args, **_kwargs):
            if url.endswith("/manifest-v2.json"):
                sink(json.dumps(data).encode())
            else:
                self.downloads.append(url)
                sink(artifact)

        return transfer

    def cycle(self, offer, *, compatible=lambda _: None, protected=True):
        with mock.patch.object(package, "_transfer", side_effect=offer):
            return service.run_cycle(
                self.worker, branch="21", base=fixtures.BASE,
                authorized=True, detect_device=lambda: self.device,
                fetch_manifest=lambda branch, base: package.fetch_manifest(branch, base, protected=True),
                verify_recovery=lambda: True, verify_policy=lambda: True,
                verify_protection=lambda: protected,
                stage_at_boot=True, verify_candidate=compatible,
            )

    def boot(self, build=None):
        return self.worker.recover_before_kodi(
            lambda: True, platform.boot_identity(self.device) if build is None else build,
        )

    def test_future_versions_install_confirm_and_revert_without_reconfiguring_kodi(self):
        first, second = "21.42.17", "21.42.18"
        self.assertEqual(self.cycle(self.offer(first)), "STAGED_FOR_BOOT")
        self.assertEqual(self.cycle(self.offer(second)), "STAGED_FOR_BOOT")
        self.assertFalse(self.worker.journal.exists())
        self.assertEqual(tx.identity(self.active)["version"], "21.2.7")
        self.assertEqual(self.kodi.calls, [])
        self.assertEqual(self.boot(), "AWAITING_TVH_HEALTH")
        self.assertEqual(tx.identity(self.active)["version"], first)
        self.health.return_value = {"health": "FAILED"}
        self.assertEqual(self.cycle(self.offer(first)), "AWAITING_TVH_HEALTH")
        self.kodi.version = first
        self.health.return_value = {"health": "PASS"}
        self.assertEqual(self.cycle(self.offer(first)), "COMMITTED")
        self.assertEqual(self.cycle(self.offer(second)), "STAGED_FOR_BOOT")
        self.assertEqual(self.boot(), "AWAITING_TVH_HEALTH")
        self.saved.write_text("new version changed configuration")
        self.assertEqual(self.boot(), "FILES_RECOVERED")
        self.assertEqual(tx.identity(self.active)["version"], first)
        self.assertEqual(self.saved.read_text(), "before")
        self.assertEqual(self.kodi.calls, [])

    def test_target_or_activity_can_prevent_download(self):
        self.assertEqual(self.cycle(self.offer("21.42.17", target="Amlogic-ne.aarch64")), "NO_COMPATIBLE_TARGET")
        self.activity.return_value = False
        for activity in ("playback", "recording"):
            with self.subTest(activity=activity):
                self.assertEqual(self.cycle(self.offer("21.42.17")), "DEFERRED_ACTIVITY")
        self.assertEqual(self.downloads, [])

    def test_converges_from_higher_local_version(self):
        self.assertEqual(self.cycle(self.offer("21.2.6")), "STAGED_FOR_BOOT")
        self.assertEqual(self.boot(), "AWAITING_TVH_HEALTH")
        self.kodi.version = "21.2.6"
        self.assertEqual(self.cycle(self.offer("21.2.6")), "COMMITTED")
        self.assertEqual(self.cycle(self.offer("21.2.6")), "UP_TO_DATE")
        self.assertFalse(self.root.exists())

    def test_equal_metadata_with_different_binary_stages_replacement(self):
        self.assertEqual(self.cycle(self.offer("21.2.7")), "STAGED_FOR_BOOT")

    def test_corruption_elf_abi_or_untrusted_boot_blocks_staging(self):
        for offer, error in ((self.offer("21.42.17", corrupt=True), "SHA256"),
                             (self.offer("21.42.17", machine=183), "ELF_MACHINE")):
            with self.assertRaisesRegex(package.PackageError, error):
                self.cycle(offer)
            self.assertFalse(self.root.exists())
        with self.assertRaisesRegex(service.UpdateServiceError, "BOOT_PROTECTION"):
            self.cycle(self.offer("21.42.17"), protected=False)
        self.assertFalse(self.root.exists())

        def incompatible(_):
            raise ValueError("incompatible addon ABI")

        with self.assertRaisesRegex(ValueError, "addon ABI"):
            self.cycle(self.offer("21.42.17"), compatible=incompatible)
        self.assertFalse(self.worker.boot_journal.exists())

    def test_firmware_change_cancels_prepared_update(self):
        self.assertEqual(self.cycle(self.offer("21.42.17")), "STAGED_FOR_BOOT")
        self.assertEqual(self.boot("different firmware build"), "CANCELLED")
        self.assertEqual(tx.identity(self.active)["version"], "21.2.7")
        self.assertEqual(self.cycle(self.offer("21.42.17")), "CANCELLED")

    def test_interruption_during_atomic_exchange_rolls_back(self):
        self.assertEqual(self.cycle(self.offer("21.42.17")), "STAGED_FOR_BOOT")
        with mock.patch.object(tx, "atomic_exchange", side_effect=OSError("test I/O failure")):
            self.assertEqual(self.boot(), "FILES_RECOVERED")
        self.assertEqual(self.boot(), "FILES_RECOVERED")
        self.assertEqual(tx.identity(self.active)["version"], "21.2.7")
