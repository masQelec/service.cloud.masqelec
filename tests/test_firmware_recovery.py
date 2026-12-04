# -*- coding: utf-8 -*-

import unittest

from lib import firmware_recovery as recovery
from lib import firmware_transaction as tx


BOOT_1 = "11111111-1111-4111-8111-111111111111"
BOOT_2 = "22222222-2222-4222-8222-222222222222"

ABSENT = recovery.ABSENT
MATCH = recovery.MATCH
INVALID = recovery.INVALID
UNKNOWN = recovery.UNKNOWN


class FirmwareRecoveryTests(unittest.TestCase):

    def decision(
        self,
        phase,
        candidate,
        destination,
        *,
        rebooted=False,
        same_inode=False,
        unknown_entries=False,
    ):

        observed = (
            recovery.RecoveryObservation(
                phase=phase,
                origin_boot_id=BOOT_1,
                current_boot_id=(
                    BOOT_2
                    if rebooted
                    else BOOT_1
                ),
                candidate=candidate,
                destination=destination,
                same_inode=same_inode,
                unknown_update_entries=unknown_entries,
            )
        )

        return recovery.recover_decision(
            observed
        )

    def test_verified_candidate(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED, MATCH, ABSENT
            ),
            "REVALIDATE_CANDIDATE",
        )

    def test_verified_after_system_reboot(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED,
                MATCH,
                ABSENT,
                rebooted=True,
            ),
            "REVALIDATE_CANDIDATE",
        )

    def test_verified_missing_candidate(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED, ABSENT, ABSENT
            ),
            "CANDIDATE_MISSING",
        )

    def test_unauthorized_handoff(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED, ABSENT, MATCH
            ),
            "BLOCK_UNAUTHORIZED_HANDOFF",
        )

    def test_interruption_before_handoff(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                MATCH,
                ABSENT,
            ),
            "RECHECK_INSTALL_AUTHORIZATION",
        )

    def test_interruption_between_link_and_unlink(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                MATCH,
                MATCH,
                same_inode=True,
            ),
            "RECOVER_INTERRUPTED_HANDOFF",
        )

    def test_interruption_after_unlink(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                ABSENT,
                MATCH,
            ),
            "RECOVER_STAGED_PACKAGE",
        )

    def test_distinct_duplicate_files(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                MATCH,
                MATCH,
            ),
            "BLOCK_DISTINCT_DUPLICATE_FILES",
        )

    def test_staged_same_boot(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                ABSENT,
                MATCH,
            ),
            "RECOVER_STAGED_PACKAGE",
        )

    def test_reboot_pending_same_boot(self):

        self.assertEqual(
            self.decision(
                tx.REBOOT_PENDING,
                ABSENT,
                MATCH,
            ),
            "RECOVER_STAGED_PACKAGE",
        )

    def test_staged_after_reboot(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                ABSENT,
                ABSENT,
                rebooted=True,
            ),
            "POST_BOOT_VERIFICATION_REQUIRED",
        )

    def test_power_loss_after_intent(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                ABSENT,
                ABSENT,
                rebooted=True,
            ),
            "POST_BOOT_VERIFICATION_REQUIRED",
        )

    def test_candidate_remains_after_boot(self):

        self.assertEqual(
            self.decision(
                tx.HANDOFF_INTENT,
                MATCH,
                ABSENT,
                rebooted=True,
            ),
            "POST_BOOT_VERIFICATION_REQUIRED",
        )

    def test_staged_package_remains_after_boot(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                ABSENT,
                MATCH,
                rebooted=True,
            ),
            "BLOCK_PACKAGE_REMAINS_AFTER_BOOT",
        )

    def test_staged_package_missing_same_boot(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                ABSENT,
                ABSENT,
            ),
            "BLOCK_TRANSACTION_FILES_MISSING",
        )

    def test_staged_returned_to_workspace(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                MATCH,
                ABSENT,
            ),
            "BLOCK_STAGED_PACKAGE_MISSING",
        )

    def test_post_boot_without_reboot(self):

        self.assertEqual(
            self.decision(
                tx.POST_BOOT_VERIFY,
                ABSENT,
                ABSENT,
            ),
            "BLOCK_POST_BOOT_WITHOUT_REBOOT",
        )

    def test_post_boot_after_reboot(self):

        self.assertEqual(
            self.decision(
                tx.POST_BOOT_VERIFY,
                ABSENT,
                ABSENT,
                rebooted=True,
            ),
            "POST_BOOT_VERIFICATION_REQUIRED",
        )

    def test_unknown_update_entries(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED,
                MATCH,
                ABSENT,
                unknown_entries=True,
            ),
            "BLOCK_UNKNOWN_UPDATE_CONTENT",
        )

    def test_corrupted_candidate(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED,
                INVALID,
                ABSENT,
            ),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_unverified_destination(self):

        self.assertEqual(
            self.decision(
                tx.STAGED,
                ABSENT,
                UNKNOWN,
            ),
            "BLOCK_UNVERIFIED_FILES",
        )

    def test_terminal_states(self):

        for phase in tx.TERMINAL_STATES:

            with self.subTest(phase=phase):

                self.assertEqual(
                    self.decision(
                        phase,
                        ABSENT,
                        ABSENT,
                    ),
                    "TERMINAL_STATE",
                )

    def test_terminal_with_staged_package(self):

        self.assertEqual(
            self.decision(
                tx.FAILED,
                ABSENT,
                MATCH,
            ),
            "BLOCK_TERMINAL_WITH_STAGED_FILE",
        )

    def test_invalid_inode_observation(self):

        self.assertEqual(
            self.decision(
                tx.VERIFIED,
                MATCH,
                ABSENT,
                same_inode=True,
            ),
            "BLOCK_INVALID_OBSERVATION",
        )

    def test_invalid_observation(self):

        self.assertEqual(
            recovery.recover_decision(None),
            "BLOCK_INVALID_OBSERVATION",
        )

    def test_invalid_phase(self):

        self.assertEqual(
            self.decision(
                "UNKNOWN_PHASE",
                ABSENT,
                ABSENT,
            ),
            "BLOCK_INVALID_OBSERVATION",
        )


if __name__ == "__main__":
    unittest.main()
