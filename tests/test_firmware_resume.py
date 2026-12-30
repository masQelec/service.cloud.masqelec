# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from dataclasses import replace
from unittest.mock import patch

from lib import firmware_finalize as finalize
from lib import firmware_handoff_cancel as cancel
from lib import firmware_install as install
from lib import firmware_reboot as reboot
from lib import firmware_policy as policy
from lib import firmware_post_boot as post
from lib import firmware_resume as resume
from lib import firmware_retirement as retirement
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx

import test_firmware_install as install_tests
import test_firmware_finalize as finalize_tests


class FirmwareResumeTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            install_tests.FirmwareInstallTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager
        self.path = self.lab.path
        self.destination = self.lab.destination

        flash = self.manager.root.parent / "flash"

        flash.mkdir(mode=0o700)

        self.verifier = post.FirmwarePostBoot(
            self.journal,
            kernel_path=flash / "kernel.img",
            system_path=flash / "SYSTEM",
            identity_provider=lambda: None,
            health_provider=lambda _: False,
        )

        self.finalizer = finalize.FirmwareFinalizer(
            self.journal,
            self.verifier,
        )

        self.resume = resume.FirmwareResume(
            self.journal,
            self.lab.installer,
            self.finalizer,
        )

    def run_resume(self):

        return self.resume.resume(
            authorized=True
        )

    def assert_private(self):

        self.assertTrue(self.path.exists())

        self.assertFalse(
            self.destination.exists()
        )

    def assert_no_reboot(self):

        self.assertNotIn(
            "reboot",
            self.lab.calls,
        )

    def stage(self):

        self.lab.lab.intent()

        self.lab.lab.deliver()

        self.lab.lab.io.adopt_staged_package(
            authorized=True
        )

    def test_requires_authorization(self):

        with self.assertRaises(
            resume.FirmwareResumeError
        ):

            self.resume.resume()

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                resume.FirmwareResumeError
            ):

                resume.FirmwareResume(
                    self.journal,
                    self.lab.installer,
                    self.finalizer,
                )

    def test_verified_candidate_preserved(self):

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.VERIFIED_CANDIDATE,
        )

        self.assertEqual(
            result.candidate,
            self.path,
        )

        self.assertFalse(
            result.allow_discovery
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_missing_verified_candidate_blocks(self):

        self.path.unlink()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertEqual(
            result.reason,
            "CANDIDATE_MISSING",
        )

    def test_verified_after_reboot_preserved(self):

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.VERIFIED_CANDIDATE,
        )

        self.assert_private()

    def test_intent_before_delivery_recovered(self):

        self.lab.lab.intent()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assertEqual(
            result.candidate,
            self.path,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_interrupted_handoff_recovered(self):

        self.lab.lab.intent()
        self.lab.lab.link()

        inode = self.path.stat().st_ino

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assertEqual(
            self.path.stat().st_ino,
            inode,
        )

        self.assertEqual(
            self.path.stat().st_nlink,
            1,
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_unrecorded_staged_delivery_recovered(self):

        self.lab.lab.intent()
        self.lab.lab.deliver()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_staged_package_recovered(self):

        self.stage()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_staged_missing_package_blocks(self):

        self.stage()
        self.destination.unlink()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_reboot_intent_never_repeated(self):

        self.stage()

        self.journal.advance(
            tx.STAGED,
            tx.REBOOT_PENDING,
            install.REBOOT_REQUEST_INTENT,
            authorized=True,
        )

        for _ in range(3):

            result = self.run_resume()

            self.assertEqual(
                result.status,
                resume.WAITING_REBOOT,
            )

        self.assertTrue(
            self.destination.exists()
        )

        self.assert_no_reboot()


    def test_external_shutdown_blocks_staged_recovery(self):

        self.stage()

        before = self.journal.read()

        self.lab.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.PENDING
            )
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.WAITING_REBOOT,
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertTrue(self.destination.exists())
        self.assert_no_reboot()

    def test_unavailable_state_blocks_staged_recovery(self):

        self.stage()

        before = self.journal.read()

        self.lab.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.UNAVAILABLE
            )
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.WAITING_REBOOT,
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertTrue(self.destination.exists())
        self.assert_no_reboot()

    def test_unknown_request_never_repeated_when_ready(self):

        self.lab.reboot_outcome = install.UNKNOWN

        self.lab.run_install()

        before = self.journal.read()

        self.lab.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.READY
            )
        )

        for _ in range(3):

            result = self.run_resume()

            self.assertEqual(
                result.status,
                resume.WAITING_REBOOT,
            )

            self.assertIn(
                reboot.READY,
                result.reason,
            )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertTrue(self.destination.exists())

        self.assertEqual(
            self.lab.calls.count("reboot"),
            1,
        )

    def test_recovery_resumes_after_shutdown_state_clears(self):

        self.stage()

        self.lab.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.PENDING
            )
        )

        self.assertEqual(
            self.run_resume().status,
            resume.WAITING_REBOOT,
        )

        self.lab.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.READY
            )
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_reboot_accepted_waits(self):

        self.lab.run_install()

        self.assertEqual(
            self.run_resume().status,
            resume.WAITING_REBOOT,
        )

        self.assertEqual(
            self.lab.calls.count("reboot"),
            1,
        )

    def test_unknown_reboot_waits(self):

        self.lab.reboot_outcome = install.UNKNOWN

        self.lab.run_install()

        self.assertEqual(
            self.run_resume().status,
            resume.WAITING_REBOOT,
        )

        self.assertTrue(
            self.destination.exists()
        )

        self.assertEqual(
            self.lab.calls.count("reboot"),
            1,
        )

    def test_unknown_reboot_reason_blocks(self):

        self.stage()

        self.journal.advance(
            tx.STAGED,
            tx.REBOOT_PENDING,
            "UNRECOGNIZED_REASON",
            authorized=True,
        )

        self.assertEqual(
            self.run_resume().status,
            resume.BLOCKED,
        )

        self.assert_no_reboot()

    def test_interrupted_local_cancellation(self):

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

                self.lab.installer.cancel_local(
                    cancel.ACTIVITY_CHANGED
                )

        self.assertTrue(self.path.exists())

        self.assertTrue(
            self.destination.exists()
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assert_private()

    def test_local_cancellation_after_reboot_blocks(self):

        self.stage()

        self.lab.installer.cancel_local(
            cancel.ACTIVITY_CHANGED
        )

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertTrue(
            self.journal.path.exists()
        )

    def test_cancelled_transaction_archived(self):

        self.journal.advance(
            tx.VERIFIED,
            tx.CANCELLED,
            "LABORATORY_TEST",
            authorized=True,
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assertFalse(
            result.allow_discovery
        )

        self.assertTrue(
            self.run_resume().allow_discovery
        )

    def test_no_transaction_unknown_update_blocks(self):

        self.journal.advance(
            tx.VERIFIED,
            tx.CANCELLED,
            "LABORATORY_TEST",
            authorized=True,
        )

        self.run_resume()

        marker = (
            self.manager.update_directory
            / "unknown.tar"
        )

        marker.write_bytes(b"preserve")

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            self.run_resume()

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

    def test_unknown_update_content_preserved(self):

        self.stage()

        marker = (
            self.manager.update_directory
            / ".nocheck"
        )

        marker.touch()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertTrue(marker.exists())

        self.assertTrue(
            self.destination.exists()
        )

        self.assert_no_reboot()

    def test_corrupted_journal_blocks(self):

        self.journal.path.write_bytes(
            b"invalid"
        )

        with self.assertRaises(
            state.FirmwareStateError
        ):

            self.run_resume()

        self.assert_private()
        self.assert_no_reboot()

    def test_superseded_candidate_archived(self):

        data = self.lab.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.lab.installer.retirement.withdraw(
            newer,
            authorized=True,
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            result.reason,
            retirement.WITHDRAWAL_REASON,
        )

        self.assert_private()

    def test_superseded_private_candidate_after_boot(self):

        data = self.lab.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.lab.installer.retirement.withdraw(
            newer,
            authorized=True,
        )

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assert_private()
        self.assert_no_reboot()

    def test_superseded_staged_package_after_boot_blocks(self):

        self.stage()

        data = self.lab.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.journal.advance(
            tx.STAGED,
            tx.BLOCKED,
            retirement.WITHDRAWAL_REASON,
            authorized=True,
        )

        self.resume.superseding_release_provider = (
            lambda: newer
        )

        before = self.destination.read_bytes()

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertEqual(
            result.reason,
            "SUPERSESSION_BOOT_CHANGED",
        )

        self.assertEqual(
            self.destination.read_bytes(),
            before,
        )

        self.assertTrue(
            self.journal.path.exists()
        )

        self.assert_no_reboot()

    def test_consumed_package_during_withdrawal_preserved(self):

        self.stage()

        data = self.lab.lab.lab.data.copy()
        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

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

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertEqual(
            result.reason,
            "SUPERSESSION_BOOT_CHANGED",
        )

        self.assertEqual(
            self.journal.read(),
            before,
        )

        self.assertFalse(result.allow_discovery)
        self.assert_no_reboot()

    def test_confirmed_withdrawal_after_boot_archived(self):

        self.stage()

        data = self.lab.lab.lab.data.copy()
        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.lab.installer.retirement.withdraw(
            newer,
            authorized=True,
        )

        self.assertEqual(
            self.journal.read()["reason"],
            retirement.CONFIRMED_WITHDRAWAL_REASON,
        )

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertFalse(self.journal.path.exists())
        self.assert_no_reboot()

    def test_pending_withdrawal_without_tar_requires_evidence(self):

        self.stage()

        data = self.lab.lab.lab.data.copy()
        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.journal.advance(
            tx.STAGED,
            tx.BLOCKED,
            retirement.WITHDRAWAL_REASON,
            authorized=True,
        )

        self.destination.unlink()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.WAITING_SUPERSEDING_RELEASE,
        )

        self.assertTrue(self.journal.path.exists())

        self.resume.superseding_release_provider = (
            lambda: newer
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertFalse(self.journal.path.exists())
        self.assert_no_reboot()

    def test_interrupted_supersession_waits_for_evidence(self):

        self.stage()

        data = self.lab.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        newer = self.lab.lab.lab.sign(data)

        self.journal.registry.observe(
            newer,
            self.journal.key,
        )

        self.journal.advance(
            tx.STAGED,
            tx.BLOCKED,
            retirement.WITHDRAWAL_REASON,
            authorized=True,
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.WAITING_SUPERSEDING_RELEASE,
        )

        self.assertTrue(
            self.destination.exists()
        )

        self.resume.superseding_release_provider = (
            lambda: newer
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertFalse(
            self.destination.exists()
        )

        self.assert_no_reboot()


class FirmwareResumePostBootTests(
    unittest.TestCase
):

    def setUp(self):

        self.lab = (
            finalize_tests.FirmwareFinalizeTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager

        import threading

        self.reboot_calls = 0

        self.installer = install.FirmwareInstaller(
            self.journal,
            library_lock=threading.Lock(),
            pvr_lock=threading.Lock(),
            activity_check=lambda: None,
            flash_check=lambda _: None,
            refresh_release=lambda: None,
            request_reboot=self.forbidden_reboot,
            reboot_check=lambda: reboot.RebootDecision(
                reboot.READY
            ),
        )

        self.resume = resume.FirmwareResume(
            self.journal,
            self.installer,
            self.lab.finalizer,
        )

    def forbidden_reboot(self):

        self.reboot_calls += 1

        raise AssertionError(
            "Recovery must not request reboot"
        )

    def run_resume(self):

        return self.resume.resume(
            authorized=True
        )

    def test_post_boot_success_archived(self):

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            result.reason,
            tx.COMPLETED,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assertEqual(
            self.reboot_calls,
            0,
        )

    def test_post_boot_failure_archived(self):

        self.lab.incorrect_system()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            result.reason,
            tx.FAILED,
        )

        self.assertTrue(
            self.lab.blocked()
        )

        self.assertEqual(
            self.reboot_calls,
            0,
        )

    def test_post_boot_health_waits(self):

        self.lab.lab.healthy = False

        result = self.run_resume()

        self.assertEqual(
            result.status,
            post.WAITING_SERVICE_HEALTH,
        )

        self.assertTrue(
            self.journal.path.exists()
        )

        self.assertFalse(
            self.lab.blocked()
        )

    def test_post_boot_health_recovers(self):

        self.lab.lab.healthy = False

        self.run_resume()

        self.lab.lab.healthy = True

        self.assertEqual(
            self.run_resume().status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            self.reboot_calls,
            0,
        )

    def test_post_boot_identity_unknown(self):

        self.lab.lab.installed = None

        result = self.run_resume()

        self.assertEqual(
            result.status,
            post.WAITING_VERIFICATION,
        )

        self.assertFalse(
            self.lab.blocked()
        )

    def test_existing_completed_transaction_archived(self):

        self.lab.resolve()

        self.assertEqual(
            self.journal.read()["phase"],
            tx.COMPLETED,
        )

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

    def test_existing_failed_transaction_archived(self):

        self.lab.incorrect_system()

        self.lab.resolve()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertTrue(
            self.lab.blocked()
        )

    def test_uncertain_handoff_preserved(self):

        data = self.journal.read()

        data["phase"] = tx.HANDOFF_INTENT
        data["reason"] = "INSTALL_AUTHORIZED"

        state.atomic_write_state(
            self.journal.path,
            data,
        )

        self.lab.incorrect_system()

        result = self.run_resume()

        self.assertEqual(
            result.status,
            resume.BLOCKED,
        )

        self.assertEqual(
            result.reason,
            "INSTALLATION_ATTEMPT_UNPROVEN",
        )

        self.assertFalse(
            self.lab.blocked()
        )


if __name__ == "__main__":
    unittest.main()
