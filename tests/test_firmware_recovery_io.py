# -*- coding: utf-8 -*-

import os
import shutil
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from unittest.mock import patch

from lib import firmware_recovery as recovery
from lib import firmware_recovery_io as io
from lib import firmware_storage as storage
from lib import firmware_transaction as tx

import test_firmware_transaction as tx_tests


class FirmwareRecoveryIOTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            tx_tests.FirmwareTransactionTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.manager = self.lab.manager
        self.journal = self.lab.journal
        self.path = self.lab.path

        self.destination = (
            self.lab.update / self.path.name
        )

        self.lab.begin()

        self.io = io.RecoveryIO(
            self.journal
        )

    def intent(self):

        return self.journal.advance(
            tx.VERIFIED,
            tx.HANDOFF_INTENT,
            "LABORATORY_TEST",
            authorized=True,
        )

    def link(self):

        os.link(
            self.path,
            self.destination,
        )

    def deliver(self):

        self.link()

        self.path.unlink()

    def test_verified_candidate(self):

        self.assertEqual(
            self.io.decision(),
            "REVALIDATE_CANDIDATE",
        )

    def test_boot_context_refreshed(self):

        expected = tx.read_boot_id()

        result = self.intent()

        self.assertEqual(
            result["origin_boot_id"],
            expected,
        )

    def test_intent_before_delivery(self):

        self.intent()

        self.assertEqual(
            self.io.decision(),
            "RECHECK_INSTALL_AUTHORIZATION",
        )

    def test_missing_candidate(self):

        self.path.unlink()

        self.assertEqual(
            self.io.decision(),
            "CANDIDATE_MISSING",
        )

    def test_corrupted_candidate(self):

        with self.path.open("r+b") as stream:

            stream.write(b"BAD")

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_candidate_symlink(self):

        other = self.lab.base / "other.tar"

        self.path.rename(other)
        self.path.symlink_to(other)

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_unknown_update_file(self):

        unknown = self.lab.update / "unknown.tar"

        unknown.write_bytes(b"preserve")

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNKNOWN_UPDATE_CONTENT",
        )

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

    def test_bypass_marker(self):

        marker = self.lab.update / ".nocheck"
        marker.touch()

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNKNOWN_UPDATE_CONTENT",
        )

        self.assertTrue(marker.exists())

    def test_unauthorized_delivery(self):

        self.deliver()

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNAUTHORIZED_HANDOFF",
        )

    def test_interrupted_handoff_detected(self):

        self.intent()
        self.link()

        observed = self.io.observe()

        self.assertTrue(
            observed.same_inode
        )

        self.assertEqual(
            observed.candidate,
            recovery.MATCH,
        )

        self.assertEqual(
            observed.destination,
            recovery.MATCH,
        )

        self.assertEqual(
            self.io.decision(),
            "RECOVER_INTERRUPTED_HANDOFF",
        )

    def test_two_independent_files(self):

        self.intent()

        shutil.copyfile(
            self.path,
            self.destination,
        )

        self.destination.chmod(0o600)

        self.assertEqual(
            self.io.decision(),
            "BLOCK_DISTINCT_DUPLICATE_FILES",
        )

    def test_unexpected_third_link(self):

        self.intent()
        self.link()

        third = self.lab.base / "third.tar"

        os.link(self.path, third)

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNVERIFIED_FILES",
        )

        self.assertEqual(
            third.stat().st_nlink,
            3,
        )

    def test_unknown_second_link(self):

        other = self.lab.base / "other.tar"

        os.link(
            self.path, other
        )

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_destination_symlink(self):

        self.intent()

        self.destination.symlink_to(
            self.path
        )

        self.assertEqual(
            self.io.decision(),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_recovery_requires_authorization(self):

        self.intent()
        self.link()

        with self.assertRaisesRegex(
            io.FirmwareRecoveryError,
            "^RECOVERY_NOT_AUTHORIZED$",
        ):

            self.io.complete_interrupted_handoff()

        self.assertTrue(self.path.exists())
        self.assertTrue(self.destination.exists())

    def test_complete_interrupted_handoff(self):

        self.intent()
        self.link()

        inode = self.path.stat().st_ino
        raw = self.path.read_bytes()

        result = (
            self.io.complete_interrupted_handoff(
                authorized=True
            )
        )

        self.assertEqual(
            result["phase"],
            tx.STAGED,
        )

        self.assertFalse(
            self.path.exists()
        )

        self.assertEqual(
            self.destination.stat().st_ino,
            inode,
        )

        self.assertEqual(
            self.destination.stat().st_nlink,
            1,
        )

        self.assertEqual(
            self.destination.read_bytes(),
            raw,
        )

    def test_adopt_existing_handoff(self):

        self.intent()
        self.deliver()

        result = self.io.adopt_staged_package(
            authorized=True
        )

        self.assertEqual(
            result["phase"],
            tx.STAGED,
        )

    def test_adopt_missing_package_rejected(self):

        self.intent()

        with self.assertRaisesRegex(
            io.FirmwareRecoveryError,
            "^STAGED_PACKAGE_NOT_CONFIRMED$",
        ):

            self.io.adopt_staged_package(
                authorized=True
            )

        self.assertTrue(self.path.exists())

    def test_recovery_revocation_blocked(self):

        self.intent()
        self.link()

        self.lab.data["enabled"] = False
        self.lab.data["release_sequence"] = 2

        revoked = self.lab.sign(
            self.lab.data
        )

        self.journal.registry.observe(
            revoked,
            self.lab.key,
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_RELEASE_NOT_CURRENT$",
        ):

            self.io.complete_interrupted_handoff(
                authorized=True
            )

        self.assertTrue(self.path.exists())
        self.assertTrue(self.destination.exists())

    def test_wrong_boot_blocks_completion(self):

        self.intent()
        self.link()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            with self.assertRaises(
                io.FirmwareRecoveryError
            ):

                self.io.complete_interrupted_handoff(
                    authorized=True
                )

        self.assertTrue(self.path.exists())
        self.assertTrue(self.destination.exists())

    def test_new_boot_consumed_package(self):

        self.intent()
        self.deliver()

        self.destination.unlink()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            self.assertEqual(
                self.io.decision(),
                "POST_BOOT_VERIFICATION_REQUIRED",
            )

    def test_sync_failure_preserves_both_links(self):

        self.intent()
        self.link()

        with patch.object(
            storage,
            "sync_directory",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(OSError):

                self.io.complete_interrupted_handoff(
                    authorized=True
                )

        self.assertTrue(self.path.exists())
        self.assertTrue(self.destination.exists())

        self.assertEqual(
            self.path.stat().st_nlink,
            2,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.HANDOFF_INTENT,
        )

    def test_interruption_after_unlink_recoverable(self):

        self.intent()
        self.link()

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

                self.io.complete_interrupted_handoff(
                    authorized=True
                )

        self.assertFalse(self.path.exists())
        self.assertTrue(self.destination.exists())

        self.assertEqual(
            self.journal.read()["phase"],
            tx.HANDOFF_INTENT,
        )

        self.assertEqual(
            self.io.decision(),
            "RECOVER_STAGED_PACKAGE",
        )

        result = self.io.adopt_staged_package(
            authorized=True
        )

        self.assertEqual(
            result["phase"],
            tx.STAGED,
        )


if __name__ == "__main__":
    unittest.main()
