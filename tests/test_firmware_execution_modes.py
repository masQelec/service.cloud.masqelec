# -*- coding: utf-8 -*-

import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_candidates as candidates
from lib import firmware_coordinator as coordinator
from lib import firmware_policy as policy
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx


class FirmwareExecutionModeTests(unittest.TestCase):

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

    def test_production_workspace_disabled(self):

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            storage.FirmwareWorkspace(
                storage.PRODUCTION_ROOT,
                storage.PRODUCTION_UPDATE,
                laboratory=False,
            )

    def test_production_paths_cannot_be_substituted(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                storage.FirmwareStorageError
            ):

                storage.FirmwareWorkspace(
                    self.manager.root,
                    self.manager.update_directory,
                    laboratory=False,
                )

    def test_production_constructor_has_no_io(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with patch.object(
                storage,
                "create_private_directory",
            ) as create:

                manager = storage.FirmwareWorkspace(
                    storage.PRODUCTION_ROOT,
                    storage.PRODUCTION_UPDATE,
                    laboratory=False,
                )

                self.assertFalse(manager.laboratory)

                create.assert_not_called()

    def test_laboratory_state_valid(self):

        registry = state.FirmwareReleaseState(
            self.manager,
            "Amlogic-ng.arm",
        )

        with self.manager.locked():

            initial = registry.initialize(
                authorized=True
            )

        self.assertEqual(
            initial["highest_sequence"],
            0,
        )

    def test_laboratory_state_blocks_wrong_runtime(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(RuntimeError):

                state.FirmwareReleaseState(
                    self.manager,
                    "Amlogic-ng.arm",
                )

    def test_laboratory_transaction_blocks_wrong_runtime(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(RuntimeError):

                tx.FirmwareTransaction(
                    self.manager,
                    "Amlogic-ng.arm",
                    b"test-key",
                )

    def test_laboratory_candidates_block_wrong_runtime(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(RuntimeError):

                candidates.CandidateRegistry(
                    self.manager
                )

    def test_production_paths_cannot_be_lab(self):

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            storage.FirmwareWorkspace(
                storage.PRODUCTION_ROOT,
                storage.PRODUCTION_UPDATE,
                laboratory=True,
            )

    def test_public_production_factory_disabled(self):

        self.assertTrue(
            callable(
                coordinator.build_production_cycle
            )
        )

        self.assertFalse(
            policy.production_enabled()
        )


if __name__ == "__main__":
    unittest.main()
