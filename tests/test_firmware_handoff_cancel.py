# -*- coding: utf-8 -*-

import os
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from unittest.mock import patch

from lib import firmware_handoff_cancel as cancel
from lib import firmware_package as package
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx

import test_firmware_recovery_io as io_tests


class FirmwareHandoffCancelTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            io_tests.FirmwareRecoveryIOTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.manager = self.lab.manager
        self.journal = self.lab.journal
        self.path = self.lab.path
        self.destination = self.lab.destination

        self.cancellation = (
            cancel.HandoffCancellation(
                self.journal
            )
        )

    def stage(self):

        self.lab.intent()
        self.lab.deliver()

        self.lab.io.adopt_staged_package(
            authorized=True
        )

    def withdraw(
        self,
        reason=cancel.ACTIVITY_CHANGED,
    ):

        return self.cancellation.cancel(
            reason,
            authorized=True,
            reboot_not_requested_or_rejected=True,
        )

    def test_requires_authorization(self):

        self.stage()

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^CANCELLATION_NOT_AUTHORIZED$",
        ):

            self.cancellation.cancel(
                cancel.ACTIVITY_CHANGED,
                reboot_not_requested_or_rejected=True,
            )

        self.assertTrue(
            self.destination.exists()
        )

    def test_uncertain_reboot_blocks_cancellation(self):

        self.stage()

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^REBOOT_OUTCOME_UNCERTAIN$",
        ):

            self.cancellation.cancel(
                cancel.REBOOT_REJECTED,
                authorized=True,
            )

        self.assertTrue(
            self.destination.exists()
        )

    def test_invalid_reason(self):

        self.stage()

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^INVALID_CANCELLATION_REASON$",
        ):

            self.withdraw("UNKNOWN")

    def test_verified_phase_not_accepted(self):

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^INVALID_CANCELLATION_PHASE$",
        ):

            self.withdraw()

        self.assertTrue(self.path.exists())

    def test_intent_before_delivery(self):

        self.lab.intent()

        self.assertEqual(
            self.withdraw(),
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assertTrue(self.path.exists())

        self.assertEqual(
            self.journal.read()["phase"],
            tx.BLOCKED,
        )

    def test_staged_candidate_restored(self):

        self.stage()

        inode = self.destination.stat().st_ino

        raw = self.destination.read_bytes()

        result = self.withdraw()

        self.assertEqual(
            result,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assertFalse(
            self.destination.exists()
        )

        self.assertEqual(
            self.path.stat().st_ino,
            inode,
        )

        self.assertEqual(
            self.path.stat().st_nlink,
            1,
        )

        self.assertEqual(
            self.path.read_bytes(),
            raw,
        )

        self.assertEqual(
            self.journal.read()["reason"],
            cancel.ACTIVITY_CHANGED,
        )

    def test_rejected_reboot_restores_candidate(self):

        self.stage()

        self.journal.advance(
            tx.STAGED,
            tx.REBOOT_PENDING,
            "LABORATORY_TEST",
            authorized=True,
        )

        self.withdraw(
            cancel.REBOOT_REJECTED
        )

        self.assertTrue(self.path.exists())

        self.assertFalse(
            self.destination.exists()
        )

    def test_abort_before_request(self):

        self.stage()

        self.withdraw(
            cancel.ABORT_BEFORE_REQUEST
        )

        self.assertTrue(self.path.exists())

    def test_interrupted_handoff_restored(self):

        self.lab.intent()
        self.lab.link()

        self.assertEqual(
            self.path.stat().st_nlink,
            2,
        )

        self.withdraw()

        self.assertFalse(
            self.destination.exists()
        )

        self.assertEqual(
            self.path.stat().st_nlink,
            1,
        )

    def test_new_boot_blocks_cancellation(self):

        self.stage()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            with self.assertRaisesRegex(
                cancel.FirmwareHandoffCancelError,
                "^CANCELLATION_BOOT_CHANGED$",
            ):

                self.withdraw()

        self.assertTrue(
            self.destination.exists()
        )

    def test_unknown_update_file_preserved(self):

        self.stage()

        unknown = (
            self.manager.update_directory
            / "unknown.tar"
        )

        unknown.write_bytes(b"preserve")

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^UNKNOWN_UPDATE_CONTENT$",
        ):

            self.withdraw()

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

        self.assertTrue(
            self.destination.exists()
        )

    def test_corrupted_destination_preserved(self):

        self.stage()

        with self.destination.open("r+b") as stream:

            stream.write(b"BAD")

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^UNVERIFIED_CANCELLATION_FILES$",
        ):

            self.withdraw()

        self.assertTrue(
            self.destination.exists()
        )

    def test_symlink_preserved(self):

        self.lab.intent()

        self.destination.symlink_to(
            self.path
        )

        with self.assertRaises(
            cancel.FirmwareHandoffCancelError
        ):

            self.withdraw()

        self.assertTrue(
            self.destination.is_symlink()
        )

    def test_distinct_duplicates_preserved(self):

        self.stage()

        self.path.write_bytes(
            self.destination.read_bytes()
        )

        self.path.chmod(0o600)

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^DISTINCT_DUPLICATE_FILES$",
        ):

            self.withdraw()

        self.assertTrue(self.path.exists())

        self.assertTrue(
            self.destination.exists()
        )

    def test_state_write_failure_preserves_tar(self):

        self.stage()

        with patch.object(
            state.os,
            "replace",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.withdraw()

        self.assertFalse(self.path.exists())

        self.assertTrue(
            self.destination.exists()
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.STAGED,
        )

    def test_private_sync_failure_recoverable(self):

        self.stage()

        original_sync = storage.sync_directory

        def failing_sync(path):

            if path == self.path.parent:

                raise OSError("test")

            return original_sync(path)

        with patch.object(
            storage,
            "sync_directory",
            side_effect=failing_sync,
        ):

            with self.assertRaises(OSError):

                self.withdraw()

        self.assertTrue(self.path.exists())

        self.assertTrue(
            self.destination.exists()
        )

        self.assertEqual(
            self.path.stat().st_nlink,
            2,
        )

        self.assertEqual(
            self.withdraw(),
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assertFalse(
            self.destination.exists()
        )

    def test_native_sync_failure_recoverable(self):

        self.stage()

        original_sync = storage.sync_directory

        def failing_sync(path):

            if path == self.manager.update_directory:

                raise OSError("test")

            return original_sync(path)

        with patch.object(
            storage,
            "sync_directory",
            side_effect=failing_sync,
        ):

            with self.assertRaises(OSError):

                self.withdraw()

        self.assertTrue(self.path.exists())

        self.assertFalse(
            self.destination.exists()
        )

        self.assertEqual(
            self.withdraw(),
            "LOCAL_CANCELLATION_COMPLETE",
        )

    def test_cancel_is_idempotent(self):

        self.stage()

        for _ in range(2):

            self.assertEqual(
                self.withdraw(),
                "LOCAL_CANCELLATION_COMPLETE",
            )

        self.assertTrue(self.path.exists())

    def test_cancelled_package_remains_valid(self):

        self.stage()

        self.withdraw()

        release = self.journal.publication(
            self.journal.read()
        )

        result = package.validate_package(
            self.path,
            release.publication,
        )

        self.assertEqual(
            result.sha256,
            release.publication.package.sha256,
        )

    def test_cancel_does_not_blacklist_package(self):

        self.stage()

        self.withdraw()

        release = self.journal.publication(
            self.journal.read()
        )

        self.assertFalse(
            self.journal.registry.package_blocked(
                release.publication.package.sha256
            )
        )

    def test_different_reason_not_accepted(self):

        self.stage()

        self.withdraw()

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^INVALID_CANCELLATION_PHASE$",
        ):

            self.withdraw(
                cancel.REBOOT_REJECTED
            )

    def test_existing_private_content_preserved(self):

        self.stage()

        unknown = self.path.parent / "unknown"
        unknown.write_bytes(b"preserve")

        with self.assertRaisesRegex(
            cancel.FirmwareHandoffCancelError,
            "^PRIVATE_CANDIDATE_NOT_EMPTY$",
        ):

            self.withdraw()

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

        self.assertTrue(
            self.destination.exists()
        )

    def test_missing_private_directory_blocks(self):

        self.stage()

        self.path.parent.rmdir()

        with self.assertRaises(
            (OSError, RuntimeError)
        ):

            self.withdraw()

        self.assertTrue(
            self.destination.exists()
        )



class FirmwareCancellationEvidenceTests(unittest.TestCase):

    def setUp(self):

        # Importacion local para evitar dependencias
        # circulares durante el descubrimiento.

        import test_firmware_resume as resume_tests

        from lib import firmware_handoff_cancel as cancellation

        self.lab = resume_tests.FirmwareResumeTests()

        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()

        self.cancellation = self.lab.resume.cancellation
        self.reason = cancellation.ACTIVITY_CHANGED
        self.error_type = cancellation.FirmwareHandoffCancelError

        self.lab.stage()

        self.assertEqual(
            self.cancel(),
            "LOCAL_CANCELLATION_COMPLETE",
        )

    def cancel(self):

        return self.cancellation.cancel(
            self.reason,
            reboot_not_requested_or_rejected=True,
            authorized=True,
        )

    def test_completed_cancellation_is_idempotent(self):

        before = self.lab.path.read_bytes()

        self.assertEqual(
            self.cancel(),
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assertEqual(
            self.lab.path.read_bytes(),
            before,
        )

        self.assertFalse(
            self.lab.destination.exists()
        )

    def test_both_packages_missing_blocks(self):

        self.lab.path.unlink()

        with self.assertRaisesRegex(
            self.error_type,
            "CANCELLED_CANDIDATE_MISSING",
        ):

            self.cancel()

        self.assertTrue(
            self.lab.journal.path.exists()
        )

        self.assertFalse(
            self.lab.destination.exists()
        )

    def test_corrupted_private_candidate_blocks(self):

        self.lab.path.write_bytes(b"corrupted")

        with self.assertRaises(RuntimeError):

            self.cancel()

        self.assertEqual(
            self.lab.path.read_bytes(),
            b"corrupted",
        )

        self.assertTrue(
            self.lab.journal.path.exists()
        )

    def test_unknown_private_content_preserved(self):

        marker = self.lab.path.parent / "unknown"

        marker.write_bytes(b"preserve")

        with self.assertRaisesRegex(
            self.error_type,
            "UNEXPECTED_CANCELLED_CANDIDATE_CONTENT",
        ):

            self.cancel()

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

        self.assertTrue(self.lab.path.exists())

    def test_missing_candidate_recovery_preserves_journal(self):

        self.lab.path.unlink()

        before = self.lab.journal.read()

        with self.assertRaises(self.error_type):

            self.lab.run_resume()

        self.assertEqual(
            self.lab.journal.read(),
            before,
        )

        self.assertFalse(
            self.lab.destination.exists()
        )


if __name__ == "__main__":
    unittest.main()
