# -*- coding: utf-8 -*-

import tempfile
import threading
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_coordinator as coordinator
from lib import firmware_cycle as cycle
from lib import firmware_install as install
from lib import firmware_policy as policy
from lib import firmware_reboot as reboot
from lib import firmware_storage as storage
from lib import firmware_transport as transport
from lib import firmware_version as version


class FirmwareCoordinatorTests(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        base = Path(temporary.name)

        self.manager = storage.FirmwareWorkspace(
            base / "firmware",
            base / "update",
            laboratory=True,
        )

        (base / "update").mkdir(mode=0o700)

        self.manager.initialize()

        self.kernel = base / "kernel.img"
        self.system = base / "SYSTEM"

        self.calls = []

        self.options = {
            "manager": self.manager,
            "target": "Amlogic-ng.arm",
            "trusted_public_key": base / "public.pem",
            "transport_provider": (
                transport.RcloneTransport(
                    binary=Path("/bin/false"),
                    laboratory=True,
                )
            ),
            "library_lock": threading.Lock(),
            "pvr_lock": threading.Lock(),
            "kernel_path": self.kernel,
            "system_path": self.system,
            "identity_provider": lambda: (
                version.FirmwareIdentity(
                    "21.2.5",
                    "20251227145339",
                )
            ),
            "installed_identity_provider": lambda: None,
            "addon_version_provider": lambda: "2.3.11",
            "activity_check": lambda: None,
            "reboot_check": lambda: (
                reboot.RebootDecision(reboot.READY)
            ),
            "flash_check": lambda _: None,
            "health_provider": lambda _: False,
            "abort_requested": lambda: False,
            "simulated_reboot": self.simulated_reboot,
            "initialize_registry": True,
        }

    def simulated_reboot(self):

        self.calls.append("SIMULATED_REBOOT")

        return install.ACCEPTED

    def build(self, **overrides):

        options = dict(self.options)
        options.update(overrides)

        return coordinator.build_laboratory_cycle(
            **options
        )

    def test_build_coordinator(self):

        built = self.build()

        self.assertIsInstance(
            built,
            cycle.FirmwareCycle,
        )

        self.assertIs(
            built.preparer.journal,
            built.journal,
        )

        self.assertIs(
            built.installer.journal,
            built.journal,
        )

        self.assertIs(
            built.recovery.installer,
            built.installer,
        )

        self.assertEqual(self.calls, [])

    def test_registry_initialized(self):

        built = self.build()

        self.assertTrue(
            built.journal.registry.path.is_file()
        )

    def test_initialization_requires_authorization(self):

        with self.assertRaisesRegex(
            coordinator.FirmwareCoordinatorError,
            "RELEASE_REGISTRY_INITIALIZATION_REQUIRED",
        ):

            self.build(
                initialize_registry=False,
            )

    def test_existing_registry_reused(self):

        original = self.build()

        path = original.journal.registry.path

        before = path.read_bytes()

        restored = self.build(
            initialize_registry=False,
        )

        self.assertEqual(
            restored.journal.registry.path,
            path,
        )

        self.assertEqual(
            path.read_bytes(),
            before,
        )

    def test_registry_corruption_preserved(self):

        original = self.build()

        path = original.journal.registry.path

        path.write_bytes(b"corrupted")

        with self.assertRaises(
            (ValueError, RuntimeError)
        ):

            self.build()

        self.assertEqual(
            path.read_bytes(),
            b"corrupted",
        )

    def test_unknown_native_content_blocks_initialization(self):

        path = (
            self.manager.update_directory
            / "unknown.tar"
        )

        path.write_bytes(b"preserve")

        with self.assertRaises(RuntimeError):

            self.build()

        self.assertEqual(
            path.read_bytes(),
            b"preserve",
        )

    def test_transaction_without_registry_blocked(self):

        path = (
            self.manager.state
            / "transaction.json"
        )

        path.write_bytes(b"preserve")

        with self.assertRaisesRegex(
            coordinator.FirmwareCoordinatorError,
            "TRANSACTION_WITHOUT_RELEASE_REGISTRY",
        ):

            self.build()

        self.assertEqual(
            path.read_bytes(),
            b"preserve",
        )

    def test_ne_target(self):

        built = self.build(
            target="Amlogic-ne.aarch64",
        )

        self.assertEqual(
            built.journal.route.target,
            "Amlogic-ne.aarch64",
        )

        self.assertEqual(
            built.journal.route.generation,
            "21",
        )

    def test_unknown_target_rejected(self):

        with self.assertRaises(ValueError):

            self.build(
                target="unsupported",
            )

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaisesRegex(
                coordinator.FirmwareCoordinatorError,
                "PRODUCTION_COORDINATOR_DISABLED",
            ):

                self.build()

    def test_invalid_provider_rejected(self):

        with self.assertRaisesRegex(
            coordinator.FirmwareCoordinatorError,
            "INVALID_COORDINATOR_PROVIDER",
        ):

            self.build(
                simulated_reboot=None,
            )

    def test_run_cycle_without_remote(self):

        built = self.build()

        with patch.object(
            transport,
            "fetch_release",
            return_value=None,
        ) as fetch:

            result = built.run_cycle(
                authorized=True
            )

        self.assertEqual(
            result.status,
            cycle.DEFERRED_REMOTE,
        )

        fetch.assert_called_once()

        self.assertEqual(self.calls, [])

        self.assertFalse(
            built.journal.path.exists()
        )

        self.assertFalse(
            list(
                self.manager.update_directory.iterdir()
            )
        )

    def test_abort_prevents_remote_access(self):

        built = self.build(
            abort_requested=lambda: True,
        )

        with patch.object(
            transport,
            "fetch_release",
        ) as fetch:

            result = built.run_cycle(
                authorized=True
            )

        self.assertEqual(
            result.status,
            cycle.DEFERRED_ABORT,
        )

        fetch.assert_not_called()

        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
