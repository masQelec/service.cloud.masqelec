# -*- coding: utf-8 -*-

import os
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from unittest.mock import patch

from lib import firmware_policy as policy
from lib import firmware_retirement as retirement
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx

import test_firmware_recovery_io as io_tests


class FirmwareRetirementTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            io_tests.FirmwareRecoveryIOTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager
        self.path = self.lab.path
        self.destination = self.lab.destination

        self.retirement = (
            retirement.FirmwareRetirement(
                self.journal
            )
        )

    def supersede(
        self,
        *,
        enabled=False,
        sequence=2,
        observe=True,
    ):

        data = self.lab.lab.data.copy()

        data["enabled"] = enabled
        data["release_sequence"] = sequence

        release = self.lab.lab.sign(data)

        if observe:

            self.journal.registry.observe(
                release,
                self.lab.lab.key,
            )

        return release

    def advance(self, current, destination):

        return self.journal.advance(
            current,
            destination,
            "LABORATORY_TEST",
            authorized=True,
        )

    def withdraw(self, release):

        return self.retirement.withdraw(
            release,
            authorized=True,
        )

    def archive(self):

        return self.retirement.archive(
            authorized=True,
        )

    def staged(self):

        self.lab.intent()
        self.lab.deliver()

        self.lab.io.adopt_staged_package(
            authorized=True
        )

    def test_production_retirement_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                retirement.FirmwareRetirementError
            ):

                retirement.FirmwareRetirement(
                    self.journal
                )

    def test_withdrawal_requires_authorization(self):

        release = self.supersede()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^WITHDRAWAL_NOT_AUTHORIZED$",
        ):

            self.retirement.withdraw(release)

        self.assertTrue(self.path.exists())

    def test_verified_candidate_revoked(self):

        release = self.supersede()

        self.assertEqual(
            self.withdraw(release),
            "WITHDRAWAL_COMPLETE",
        )

        self.assertTrue(self.path.exists())

        self.assertEqual(
            self.journal.read()["phase"],
            tx.BLOCKED,
        )

    def test_staged_package_revoked(self):

        self.staged()

        release = self.supersede()

        self.assertEqual(
            self.withdraw(release),
            "WITHDRAWAL_COMPLETE",
        )

        self.assertFalse(
            self.destination.exists()
        )

        self.assertEqual(
            self.journal.read()["reason"],
            retirement.CONFIRMED_WITHDRAWAL_REASON,
        )

    def test_reboot_pending_package_not_withdrawn(self):

        self.staged()

        self.advance(
            tx.STAGED,
            tx.REBOOT_PENDING,
        )

        release = self.supersede()

        before = self.journal.read()
        raw = self.destination.read_bytes()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^INVALID_WITHDRAWAL_PHASE$",
        ):

            self.withdraw(release)

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertEqual(
            self.destination.read_bytes(),
            raw,
        )

    def test_interrupted_handoff_revoked(self):

        self.lab.intent()
        self.lab.link()

        inode = self.path.stat().st_ino
        raw = self.path.read_bytes()

        release = self.supersede()

        self.withdraw(release)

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

    def test_new_enabled_release_supersedes(self):

        self.staged()

        release = self.supersede(
            enabled=True
        )

        self.withdraw(release)

        self.assertFalse(
            self.destination.exists()
        )

    def test_old_sequence_not_authorized(self):

        original = self.lab.lab.release

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^SUPERSEDING_SEQUENCE_REQUIRED$",
        ):

            self.withdraw(original)

    def test_unobserved_release_rejected(self):

        self.staged()

        release = self.supersede(
            observe=False
        )

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^SUPERSEDING_RELEASE_NOT_CURRENT$",
        ):

            self.withdraw(release)

        self.assertTrue(
            self.destination.exists()
        )

    def test_unknown_update_file_preserved(self):

        self.staged()

        unknown = (
            self.lab.lab.update / "unknown.tar"
        )

        unknown.write_bytes(b"preserve")

        release = self.supersede()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^UNKNOWN_UPDATE_CONTENT$",
        ):

            self.withdraw(release)

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

        self.assertTrue(
            self.destination.exists()
        )

    def test_corrupted_destination_preserved(self):

        self.staged()

        with self.destination.open("r+b") as stream:

            stream.write(b"BAD")

        release = self.supersede()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^UNVERIFIED_WITHDRAWAL_FILES$",
        ):

            self.withdraw(release)

        self.assertTrue(
            self.destination.exists()
        )

    def test_symlink_destination_preserved(self):

        self.lab.intent()

        self.destination.symlink_to(
            self.path
        )

        release = self.supersede()

        with self.assertRaises(
            retirement.FirmwareRetirementError
        ):

            self.withdraw(release)

        self.assertTrue(
            self.destination.is_symlink()
        )

        self.assertTrue(
            self.path.exists()
        )

    def test_unauthorized_delivery_not_removed(self):

        self.lab.deliver()

        release = self.supersede()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^UNAUTHORIZED_HANDOFF$",
        ):

            self.withdraw(release)

        self.assertTrue(
            self.destination.exists()
        )

    def test_new_boot_blocks_withdrawal(self):

        self.staged()

        release = self.supersede()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            with self.assertRaisesRegex(
                retirement.FirmwareRetirementError,
                "^WITHDRAWAL_BOOT_CHANGED$",
            ):

                self.withdraw(release)

        self.assertTrue(
            self.destination.exists()
        )

    def test_journal_write_failure_preserves_tar(self):

        self.staged()

        release = self.supersede()

        with patch.object(
            state.os,
            "replace",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.withdraw(release)

        self.assertTrue(
            self.destination.exists()
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.STAGED,
        )

    def test_withdrawal_idempotent(self):

        self.staged()

        release = self.supersede()

        for _ in range(2):

            self.assertEqual(
                self.withdraw(release),
                "WITHDRAWAL_COMPLETE",
            )

        self.assertFalse(
            self.destination.exists()
        )

    def test_withdrawal_sync_failure_recoverable(self):

        self.staged()

        release = self.supersede()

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

                self.withdraw(release)

        self.assertEqual(
            self.journal.read()["phase"],
            tx.BLOCKED,
        )

        self.assertEqual(
            self.withdraw(release),
            "WITHDRAWAL_COMPLETE",
        )

    def test_active_transaction_not_archived(self):

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^TRANSACTION_NOT_TERMINAL$",
        ):

            self.archive()

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_archive_requires_authorization(self):

        self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^ARCHIVE_NOT_AUTHORIZED$",
        ):

            self.retirement.archive()

    def test_archive_cancelled_transaction(self):

        expected = self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        destination = self.archive()

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assertTrue(
            self.path.exists()
        )

        self.assertEqual(
            state.decode_state(
                state.read_private_file(
                    destination
                )
            ),
            expected,
        )

        self.assertEqual(
            destination.stat().st_mode & 0o777,
            0o600,
        )

    def test_archive_withdrawn_transaction(self):

        self.staged()

        self.withdraw(
            self.supersede()
        )

        result = self.archive()

        self.assertTrue(result.exists())

        self.assertFalse(
            self.journal.path.exists()
        )

    def test_archive_preserves_staged_tar(self):

        self.staged()

        self.advance(
            tx.STAGED,
            tx.BLOCKED,
        )

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            self.archive()

        self.assertTrue(
            self.destination.exists()
        )

    def test_failed_transaction_requires_registry(self):

        self.lab.intent()

        self.advance(
            tx.HANDOFF_INTENT,
            tx.FAILED,
        )

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^FAILED_PACKAGE_NOT_REGISTERED$",
        ):

            self.archive()

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_failed_transaction_archive(self):

        self.lab.intent()

        self.advance(
            tx.HANDOFF_INTENT,
            tx.FAILED,
        )

        release = self.lab.lab.release

        self.journal.registry.record_failure(
            release,
            self.lab.lab.key,
            authorized=True,
        )

        result = self.archive()

        self.assertTrue(result.exists())

        self.assertTrue(
            self.journal.registry.package_blocked(
                release.publication.package.sha256
            )
        )

    def test_unknown_blocked_reason_requires_review(self):

        self.advance(
            tx.VERIFIED,
            tx.BLOCKED,
        )

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^BLOCKED_TRANSACTION_REQUIRES_REVIEW$",
        ):

            self.archive()

    def test_archive_existing_identical_copy(self):

        data = self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        directory = storage.create_private_directory(
            self.retirement.archive_directory
        )

        destination = (
            directory
            / (data["transaction_id"] + ".json")
        )

        state.atomic_write_state(
            destination,
            data,
            create=True,
        )

        result = self.archive()

        self.assertEqual(
            result,
            destination,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

    def test_archive_conflict_preserves_both(self):

        data = self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        directory = storage.create_private_directory(
            self.retirement.archive_directory
        )

        destination = (
            directory
            / (data["transaction_id"] + ".json")
        )

        conflicting = data.copy()

        conflicting["reason"] = "OTHER_REASON"

        state.atomic_write_state(
            destination,
            conflicting,
            create=True,
        )

        before = destination.read_bytes()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^ARCHIVE_TRANSACTION_CONFLICT$",
        ):

            self.archive()

        self.assertEqual(
            destination.read_bytes(),
            before,
        )

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_archive_write_failure_preserves_journal(self):

        self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        before = self.journal.path.read_bytes()

        with patch.object(
            state,
            "atomic_write_state",
            side_effect=state.FirmwareStateError(
                "test"
            ),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.archive()

        self.assertEqual(
            self.journal.path.read_bytes(),
            before,
        )

    def test_archive_interruption_before_journal_removal(self):

        data = self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        original_unlink = type(
            self.journal.path
        ).unlink

        journal_path = self.journal.path

        def failing_unlink(path, *args, **kwargs):

            if path == journal_path:

                raise OSError("test")

            return original_unlink(
                path, *args, **kwargs
            )

        with patch.object(
            type(journal_path),
            "unlink",
            new=failing_unlink,
        ):

            with self.assertRaises(OSError):

                self.archive()

        self.assertTrue(journal_path.exists())

        destination = (
            self.retirement.archive_directory
            / (data["transaction_id"] + ".json")
        )

        self.assertTrue(destination.exists())

        self.assertEqual(
            self.archive(),
            destination,
        )

        self.assertFalse(journal_path.exists())

    def test_new_transaction_after_archive(self):

        self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        previous = self.archive()

        new = self.journal.begin(
            self.path,
            self.lab.lab.release,
            tx.read_boot_id(),
            authorized=True,
        )

        self.assertNotEqual(
            previous.stem,
            new["transaction_id"],
        )

        self.assertTrue(previous.exists())

        self.assertEqual(
            new["phase"],
            tx.VERIFIED,
        )



    def test_private_withdrawal_reason_persisted(self):

        self.withdraw(self.supersede())

        self.assertEqual(
            self.journal.read()["reason"],
            retirement.PRIVATE_WITHDRAWAL_REASON,
        )

        self.assertTrue(self.path.exists())
        self.assertFalse(self.destination.exists())

    def test_private_withdrawal_missing_candidate_blocks(self):

        self.path.unlink()

        release = self.supersede()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^PRIVATE_WITHDRAWAL_CANDIDATE_MISSING$",
        ):

            self.withdraw(release)

        self.assertEqual(
            self.journal.read()["phase"],
            tx.VERIFIED,
        )

    def test_pending_withdrawal_cannot_be_archived(self):

        self.staged()
        self.supersede()

        self.journal.advance(
            tx.STAGED,
            tx.BLOCKED,
            retirement.WITHDRAWAL_REASON,
            authorized=True,
        )

        self.destination.unlink()

        before = self.journal.read()

        with self.assertRaisesRegex(
            retirement.FirmwareRetirementError,
            "^BLOCKED_TRANSACTION_REQUIRES_REVIEW$",
        ):

            self.archive()

        self.assertEqual(
            self.journal.read(),
            before,
        )

    def test_withdrawal_confirmation_write_failure(self):

        self.staged()
        release = self.supersede()

        original = state.atomic_write_state

        def failing(path, data, **kwargs):

            if (
                path == self.journal.path
                and data.get("reason")
                == retirement.CONFIRMED_WITHDRAWAL_REASON
            ):

                raise state.FirmwareStateError("test")

            return original(path, data, **kwargs)

        with patch.object(
            state,
            "atomic_write_state",
            side_effect=failing,
        ):

            with self.assertRaises(state.FirmwareStateError):

                self.withdraw(release)

        self.assertFalse(self.destination.exists())

        self.assertEqual(
            self.journal.read()["reason"],
            retirement.WITHDRAWAL_REASON,
        )

        self.assertEqual(
            self.withdraw(release),
            "WITHDRAWAL_COMPLETE",
        )

        self.assertEqual(
            self.journal.read()["reason"],
            retirement.CONFIRMED_WITHDRAWAL_REASON,
        )

    def test_confirmed_withdrawal_archive_after_boot(self):

        self.staged()
        self.withdraw(self.supersede())

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            archived = self.archive()

        self.assertTrue(archived.exists())
        self.assertFalse(self.journal.path.exists())

    def test_pending_withdrawal_after_boot_rejected(self):

        self.staged()
        release = self.supersede()

        self.journal.advance(
            tx.STAGED,
            tx.BLOCKED,
            retirement.WITHDRAWAL_REASON,
            authorized=True,
        )

        self.destination.unlink()

        before = self.journal.read()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            with self.assertRaisesRegex(
                retirement.FirmwareRetirementError,
                "^WITHDRAWAL_BOOT_CHANGED$",
            ):

                self.withdraw(release)

        self.assertEqual(
            self.journal.read(),
            before,
        )


if __name__ == "__main__":
    unittest.main()
