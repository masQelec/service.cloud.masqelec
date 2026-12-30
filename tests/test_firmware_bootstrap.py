# -*- coding: utf-8 -*-

import hashlib
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lib import firmware_bootstrap as bootstrap
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx


class FirmwareBootstrapTests(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        base = Path(temporary.name)

        self.manager = storage.FirmwareWorkspace(
            base / "firmware",
            base / "update",
            laboratory=True,
        )

        self.manager.update_directory.mkdir(
            mode=0o700
        )

        self.manager.initialize()

        self.journal = tx.FirmwareTransaction(
            self.manager,
            "Amlogic-ng.arm",
            b"laboratory-key",
        )

        self.instance = bootstrap.FirmwareBootstrap(
            self.journal
        )

        self.publication = SimpleNamespace(
            release_sequence=10,
        )

        self.digest = hashlib.sha256(
            b"trusted-bootstrap"
        ).hexdigest()

        # El contrato criptografico se prueba
        # por separado en signature y manifest.

        self.authentication = patch.object(
            self.journal.registry,
            "authenticate",
            side_effect=lambda *args: (
                self.publication,
                self.digest,
            ),
        )

        self.authentication.start()

        self.addCleanup(
            self.authentication.stop
        )

    def initialize(self):

        return self.instance.initialize(
            object(),
            authorized=True,
        )

    def test_initial_sequence_not_zero(self):

        with self.manager.locked():

            result = self.initialize()

            self.assertEqual(
                result["highest_sequence"], 10
            )

            self.assertEqual(
                result["manifest_sha256"],
                self.digest,
            )

            self.assertTrue(
                self.instance.marker.is_file()
            )

    def test_repeat_initialization(self):

        with self.manager.locked():

            original = self.initialize()

            self.assertEqual(
                self.initialize(),
                original,
            )

    def test_missing_registry_not_recreated(self):

        with self.manager.locked():

            self.initialize()

            self.journal.registry.path.unlink()

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_PARTIAL_STATE",
            ):

                self.initialize()

            self.assertFalse(
                self.journal.registry.path.exists()
            )

    def test_missing_marker_not_recreated(self):

        with self.manager.locked():

            self.initialize()

            self.instance.marker.unlink()

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_PARTIAL_STATE",
            ):

                self.initialize()

            self.assertFalse(
                self.instance.marker.exists()
            )

    def test_corrupted_marker_preserved(self):

        with self.manager.locked():

            self.initialize()

            self.instance.marker.write_bytes(
                b"corrupted"
            )

            with self.assertRaises(
                (ValueError, RuntimeError)
            ):

                self.initialize()

            self.assertEqual(
                self.instance.marker.read_bytes(),
                b"corrupted",
            )

    def test_corrupted_registry_preserved(self):

        with self.manager.locked():

            self.initialize()

            self.journal.registry.path.write_bytes(
                b"corrupted"
            )

            with self.assertRaises(
                (ValueError, RuntimeError)
            ):

                self.initialize()

            self.assertEqual(
                self.journal.registry.path.read_bytes(),
                b"corrupted",
            )

    def test_existing_transaction_blocks_bootstrap(self):

        with self.manager.locked():

            self.journal.path.write_bytes(
                b"preserve"
            )

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_EXISTING_TRANSACTION",
            ):

                self.initialize()

    def test_unknown_state_blocks_bootstrap(self):

        with self.manager.locked():

            (self.manager.state / "unknown").touch()

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_EXISTING_STATE",
            ):

                self.initialize()

    def test_unknown_workspace_blocks_bootstrap(self):

        with self.manager.locked():

            (self.manager.workspace / "unknown").mkdir()

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_EXISTING_WORKSPACE",
            ):

                self.initialize()

    def test_unknown_native_package_blocks_bootstrap(self):

        with self.manager.locked():

            path = (
                self.manager.update_directory
                / "unknown.tar"
            )

            path.write_bytes(b"preserve")

            with self.assertRaises(RuntimeError):

                self.initialize()

            self.assertEqual(
                path.read_bytes(),
                b"preserve",
            )

    def test_registry_sequence_rollback_rejected(self):

        with self.manager.locked():

            current = self.initialize()

            current["highest_sequence"] = 9

            self.journal.registry.write(current)

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_REGISTRY_ROLLBACK",
            ):

                self.initialize()

    def test_same_sequence_conflict(self):

        with self.manager.locked():

            current = self.initialize()

            current["manifest_sha256"] = "b" * 64

            self.journal.registry.write(current)

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_REGISTRY_CONFLICT",
            ):

                self.initialize()

    def test_higher_sequence_preserved(self):

        with self.manager.locked():

            current = self.initialize()

            current["highest_sequence"] = 20

            current["manifest_sha256"] = "c" * 64

            self.journal.registry.write(current)

            self.assertEqual(
                self.initialize(),
                current,
            )

    def test_new_director_floor_blocks_old_registry(self):

        with self.manager.locked():

            self.initialize()

            self.publication.release_sequence = 11

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_DIRECTOR_FLOOR_NOT_MET",
            ):

                self.initialize()

    def test_requires_authorization(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_NOT_AUTHORIZED",
            ):

                self.instance.initialize(
                    object()
                )

    def test_marker_write_interruption_blocks_retry(self):

        with self.manager.locked():

            original = state.atomic_write_state

            def interrupted(path, data, **kwargs):

                if path == self.journal.registry.path:

                    raise RuntimeError(
                        "SIMULATED_INTERRUPTION"
                    )

                return original(
                    path, data, **kwargs
                )

            with patch.object(
                state,
                "atomic_write_state",
                side_effect=interrupted,
            ):

                with self.assertRaisesRegex(
                    RuntimeError,
                    "SIMULATED_INTERRUPTION",
                ):

                    self.initialize()

            self.assertTrue(
                self.instance.marker.exists()
            )

            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_PARTIAL_STATE",
            ):

                self.initialize()

    def test_unconfigured_bootstrap_blocks(self):

        from unittest.mock import patch

        with patch.object(
            bootstrap,
            "BOOTSTRAP_SHA256",
            {},
        ):
            with self.assertRaisesRegex(
                bootstrap.FirmwareBootstrapError,
                "BOOTSTRAP_NOT_CONFIGURED",
            ):

                bootstrap.load_bootstrap(
                    "Amlogic-ng.arm",
                    b"test-key",
                )


if __name__ == "__main__":
    unittest.main()
