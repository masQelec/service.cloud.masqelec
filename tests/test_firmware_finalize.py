# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from dataclasses import replace
from unittest.mock import patch

from lib import firmware_finalize as finalize
from lib import firmware_policy as policy
from lib import firmware_post_boot as post
from lib import firmware_state as state
from lib import firmware_transaction as tx

import test_firmware_post_boot as post_tests


class FirmwareFinalizeTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            post_tests.FirmwarePostBootTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager
        self.verifier = self.lab.verifier

        self.finalizer = (
            finalize.FirmwareFinalizer(
                self.journal,
                self.verifier,
            )
        )

        self.boot_patch = patch.object(
            tx,
            "read_boot_id",
            return_value=self.lab.new_boot,
        )

        self.boot_patch.start()

        self.addCleanup(
            self.boot_patch.stop
        )

    def resolve(self):

        return self.finalizer.resolve(
            authorized=True
        )

    def archive(self):

        return self.finalizer.archive(
            authorized=True
        )

    def blocked(self):

        return self.journal.registry.package_blocked(
            self.lab.publication.package.sha256
        )

    def incorrect_system(self):

        self.lab.installed = replace(
            self.lab.installed,
            version_id="21.2.5",
            version_text=(
                "21.2.5-Omega_devel_"
                "20250919152246"
            ),
        )

    def test_requires_authorization(self):

        with self.assertRaises(
            finalize.FirmwareFinalizeError
        ):

            self.finalizer.resolve()

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                finalize.FirmwareFinalizeError
            ):

                finalize.FirmwareFinalizer(
                    self.journal,
                    self.verifier,
                )

    def test_successful_finalization(self):

        result = self.resolve()

        self.assertEqual(
            result.status,
            post.COMPLETED,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.COMPLETED,
        )

        self.assertFalse(self.blocked())

    def test_successful_archive(self):

        self.resolve()

        data = self.journal.read()

        destination = self.archive()

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assertEqual(
            state.decode_state(
                state.read_private_file(
                    destination
                )
            ),
            data,
        )

    def test_health_failure_not_permanent(self):

        before = self.journal.read()

        self.lab.healthy = False

        self.assertEqual(
            self.resolve().status,
            post.WAITING_SERVICE_HEALTH,
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertFalse(self.blocked())

    def test_health_recovers(self):

        self.lab.healthy = False

        self.resolve()

        self.lab.healthy = True

        self.assertEqual(
            self.resolve().status,
            post.COMPLETED,
        )

    def test_identity_unavailable(self):

        self.lab.installed = None

        before = self.journal.read()

        self.assertEqual(
            self.resolve().status,
            post.WAITING_VERIFICATION,
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertFalse(self.blocked())

    def test_failed_installation_persisted(self):

        self.incorrect_system()

        result = self.resolve()

        self.assertEqual(
            result.status,
            post.FAILED,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.FAILED,
        )

        self.assertTrue(self.blocked())

    def test_failed_installation_archived(self):

        self.incorrect_system()

        self.resolve()

        archived = self.archive()

        self.assertTrue(archived.exists())
        self.assertTrue(self.blocked())

        self.assertFalse(
            self.journal.path.exists()
        )

    def test_uncertain_handoff_not_blacklisted(self):

        data = self.journal.read()

        data["phase"] = tx.HANDOFF_INTENT
        data["reason"] = "INSTALL_AUTHORIZED"

        state.atomic_write_state(
            self.journal.path,
            data,
        )

        self.incorrect_system()

        result = self.resolve()

        self.assertEqual(
            result.status,
            post.BLOCKED,
        )

        self.assertEqual(
            result.reason,
            "INSTALLATION_ATTEMPT_UNPROVEN",
        )

        self.assertFalse(self.blocked())

        self.assertEqual(
            self.journal.read()["phase"],
            tx.HANDOFF_INTENT,
        )

    def test_registry_write_failure_preserves_transaction(self):

        self.incorrect_system()

        before = self.journal.read()

        with patch.object(
            self.journal.registry,
            "record_failure",
            side_effect=state.FirmwareStateError(
                "test"
            ),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.resolve()

        self.assertEqual(
            self.journal.read(),
            before,
        )

    def test_failure_after_blacklist_recoverable(self):

        self.incorrect_system()

        with patch.object(
            self.journal,
            "advance",
            side_effect=state.FirmwareStateError(
                "test"
            ),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.resolve()

        self.assertTrue(self.blocked())

        self.assertEqual(
            self.journal.read()["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertEqual(
            self.resolve().status,
            post.FAILED,
        )

    def test_terminal_resolution_idempotent(self):

        first = self.resolve()
        second = self.resolve()

        self.assertEqual(first, second)

        self.assertEqual(
            self.lab.health_calls,
            1,
        )

    def test_unknown_update_content_preserved(self):

        marker = (
            self.manager.update_directory
            / "unknown.tar"
        )

        marker.write_bytes(b"preserve")

        before = self.journal.read()

        self.assertEqual(
            self.resolve().status,
            post.BLOCKED,
        )

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

    def test_active_transaction_not_archived(self):

        with self.assertRaises(
            finalize.FirmwareFinalizeError
        ):

            self.archive()

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_archive_requires_authorization(self):

        self.resolve()

        with self.assertRaises(
            finalize.FirmwareFinalizeError
        ):

            self.finalizer.archive()

    def test_archive_failure_recoverable(self):

        self.resolve()

        before = self.journal.read()

        with patch.object(
            self.finalizer.retirement,
            "archive",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(OSError):

                self.archive()

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertTrue(
            self.archive().exists()
        )


if __name__ == "__main__":
    unittest.main()
