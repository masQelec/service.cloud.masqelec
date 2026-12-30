# -*- coding: utf-8 -*-

import threading
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from unittest.mock import patch

from lib import firmware_activity as activity
from lib import firmware_handoff_cancel as cancel
from lib import firmware_install as install
from lib import firmware_reboot as reboot
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx
from lib import firmware_version as version

import test_firmware_recovery_io as io_tests


class FirmwareInstallTests(unittest.TestCase):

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

        self.release = self.lab.lab.release

        self.library = threading.Lock()
        self.pvr = threading.Lock()

        self.calls = []
        self.activity_calls = 0

        self.activity_status = activity.IDLE
        self.busy_at = None
        self.flash_free = 1024**3

        self.reboot_outcome = install.ACCEPTED

        self.installer = install.FirmwareInstaller(
            self.journal,
            library_lock=self.library,
            pvr_lock=self.pvr,
            activity_check=self.activity_check,
            flash_check=self.flash_check,
            refresh_release=self.refresh_release,
            request_reboot=self.request_reboot,
            reboot_check=lambda: reboot.RebootDecision(
                reboot.READY
            ),
        )

        self.space_patch = patch.object(
            storage,
            "available_bytes",
            return_value=1024**3,
        )

        self.space_patch.start()

        self.addCleanup(
            self.space_patch.stop
        )

    def activity_check(self):

        self.activity_calls += 1

        if (
            self.busy_at is not None
            and self.activity_calls
            >= self.busy_at
        ):

            return activity.decision(
                activity.DEFERRED_USER_ACTIVITY
            )

        return activity.decision(
            self.activity_status
        )

    def flash_check(self, publication):

        self.calls.append("flash")

        return storage.SpaceDecision(
            self.flash_free,
            32 * storage.MIB,
        )

    def refresh_release(self):

        self.calls.append("refresh")

        return self.release

    def request_reboot(self):

        self.calls.append("reboot")

        self.assertTrue(
            self.library.locked()
        )

        self.assertTrue(
            self.pvr.locked()
        )

        self.assertTrue(
            self.destination.exists()
        )

        data = self.journal.read()

        self.assertEqual(
            data["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertEqual(
            data["reason"],
            install.REBOOT_REQUEST_INTENT,
        )

        return self.reboot_outcome

    def run_install(
        self,
        *,
        authorized=True,
        local_version="21.2.5",
        addon_version="2.3.11",
    ):

        return self.installer.install(
            version.FirmwareIdentity(
                local_version
            ),
            addon_version,
            authorized=authorized,
        )

    def assert_private(self):

        self.assertTrue(self.path.exists())

        self.assertFalse(
            self.destination.exists()
        )

    def test_requires_authorization(self):

        with self.assertRaisesRegex(
            install.FirmwareInstallError,
            "^INSTALL_NOT_AUTHORIZED$",
        ):

            self.run_install(
                authorized=False
            )

        self.assert_private()

    def test_idle_install_accepted(self):

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_ACCEPTED,
        )

        self.assertEqual(
            self.calls.count("reboot"), 1
        )

        self.assertEqual(
            self.journal.read()["reason"],
            install.REBOOT_REQUEST_ACCEPTED,
        )

        self.assertTrue(
            self.destination.exists()
        )

        self.assertFalse(
            self.path.exists()
        )

        self.assertFalse(
            self.library.locked()
        )

        self.assertFalse(
            self.pvr.locked()
        )

    def test_initial_activity_blocks_install(self):

        self.activity_status = (
            activity.DEFERRED_USER_ACTIVITY
        )

        result = self.run_install()

        self.assertEqual(
            result.status,
            activity.DEFERRED_USER_ACTIVITY,
        )

        self.assert_private()

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_activity_before_handoff(self):

        self.busy_at = 2

        result = self.run_install()

        self.assertEqual(
            result.status,
            activity.DEFERRED_USER_ACTIVITY,
        )

        self.assert_private()

        self.assertEqual(
            self.journal.read()["phase"],
            tx.VERIFIED,
        )

    def test_activity_after_handoff(self):

        self.busy_at = 3

        result = self.run_install()

        self.assertEqual(
            result.status,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assert_private()

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_activity_before_request(self):

        self.busy_at = 4

        result = self.run_install()

        self.assertEqual(
            result.status,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assert_private()

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_library_busy(self):

        self.library.acquire()

        try:

            result = self.run_install()

            self.assertEqual(
                result.status,
                activity.DEFERRED_MAINTENANCE,
            )

        finally:

            self.library.release()

        self.assert_private()

    def test_pvr_busy(self):

        self.pvr.acquire()

        try:

            result = self.run_install()

            self.assertEqual(
                result.status,
                activity.DEFERRED_MAINTENANCE,
            )

        finally:

            self.pvr.release()

        self.assert_private()

    def test_insufficient_flash(self):

        self.flash_free = 0

        result = self.run_install()

        self.assertEqual(
            result.status,
            "DEFERRED_FLASH_SPACE",
        )

        self.assert_private()

    def test_insufficient_storage(self):

        with patch.object(
            storage,
            "available_bytes",
            return_value=0,
        ):

            result = self.run_install()

        self.assertEqual(
            result.status,
            "DEFERRED_STORAGE_SPACE",
        )

        self.assert_private()

    def test_flash_changes_after_handoff(self):

        decisions = iter([
            storage.SpaceDecision(
                1024**3,
                32 * storage.MIB,
            ),
            storage.SpaceDecision(
                0,
                32 * storage.MIB,
            ),
        ])

        self.installer.flash_check = (
            lambda _: next(decisions)
        )

        result = self.run_install()

        self.assertEqual(
            result.status,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assert_private()

    def test_remote_unavailable(self):

        self.installer.refresh_release = (
            lambda: None
        )

        result = self.run_install()

        self.assertEqual(
            result.status,
            "DEFERRED_REMOTE_AUTHORIZATION",
        )

        self.assert_private()

    def test_revocation_blocks_install(self):

        data = self.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        self.release = self.lab.lab.sign(data)

        result = self.run_install()

        self.assertEqual(
            result.status,
            "RELEASE_SUPERSEDED",
        )

        self.assert_private()

        self.assertEqual(
            self.journal.read()["phase"],
            tx.BLOCKED,
        )

    def test_old_director_blocks_install(self):

        result = self.run_install(
            addon_version="2.3.10"
        )

        self.assertEqual(
            result.status,
            "DIRECTOR_UPDATE_REQUIRED",
        )

        self.assert_private()

    def test_reboot_rejected(self):

        self.reboot_outcome = install.REJECTED

        result = self.run_install()

        self.assertEqual(
            result.status,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assertEqual(
            self.journal.read()["reason"],
            cancel.REBOOT_REJECTED,
        )

        self.assert_private()

    def test_reboot_unknown(self):

        self.reboot_outcome = install.UNKNOWN

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertTrue(
            self.destination.exists()
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.REBOOT_PENDING,
        )

    def test_reboot_exception_is_unknown(self):

        def failing_reboot():

            raise TimeoutError("test")

        self.installer.request_reboot = (
            failing_reboot
        )

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertTrue(
            self.destination.exists()
        )

    def test_invalid_reboot_result_is_unknown(self):

        self.reboot_outcome = True

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_UNKNOWN,
        )

    def test_no_duplicate_reboot(self):

        self.run_install()

        with self.assertRaisesRegex(
            install.FirmwareInstallError,
            "^INSTALL_REQUIRES_VERIFIED_PHASE$",
        ):

            self.run_install()

        self.assertEqual(
            self.calls.count("reboot"), 1
        )

    def test_handoff_failure_requires_recovery(self):

        with patch.object(
            self.manager,
            "handoff",
            side_effect=OSError("test"),
        ):

            result = self.run_install()

        self.assertEqual(
            result.status,
            "HANDOFF_RECOVERY_REQUIRED",
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.HANDOFF_INTENT,
        )

        self.assert_private()

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_partial_handoff_requires_recovery(self):

        def partial(*args, **kwargs):

            self.lab.link()

            raise OSError("test")

        with patch.object(
            self.manager,
            "handoff",
            side_effect=partial,
        ):

            result = self.run_install()

        self.assertEqual(
            result.status,
            "HANDOFF_RECOVERY_REQUIRED",
        )

        self.assertEqual(
            self.lab.io.decision(),
            "RECOVER_INTERRUPTED_HANDOFF",
        )

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_intent_failure_prevents_handoff(self):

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

                self.run_install()

        self.assert_private()

        self.assertNotIn(
            "reboot", self.calls
        )

    def test_reboot_intent_failure_prevents_request(self):

        original = self.journal.advance

        def failing_advance(
            expected,
            destination,
            *args,
            **kwargs,
        ):

            if destination == tx.REBOOT_PENDING:

                raise state.FirmwareStateError(
                    "test"
                )

            return original(
                expected,
                destination,
                *args,
                **kwargs,
            )

        with patch.object(
            self.journal,
            "advance",
            side_effect=failing_advance,
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.run_install()

        self.assertNotIn(
            "reboot", self.calls
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.STAGED,
        )

    def test_reboot_result_write_failure(self):

        with patch.object(
            self.installer,
            "persist_reboot_result",
            side_effect=state.FirmwareStateError(
                "test"
            ),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.run_install()

        self.assertEqual(
            self.journal.read()["reason"],
            install.REBOOT_REQUEST_INTENT,
        )

        self.assertEqual(
            self.calls.count("reboot"), 1
        )

        self.assertTrue(
            self.destination.exists()
        )

    def test_archive_local_cancellation(self):

        self.reboot_outcome = install.REJECTED

        self.run_install()

        data = self.journal.read()

        archived = (
            self.installer.archive_local_cancellation(
                authorized=True
            )
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assert_private()

        self.assertEqual(
            state.decode_state(
                state.read_private_file(
                    archived
                )
            ),
            data,
        )

    def test_retry_after_local_cancellation(self):

        self.reboot_outcome = install.REJECTED

        self.run_install()

        self.installer.archive_local_cancellation(
            authorized=True
        )

        self.journal.begin(
            self.path,
            self.release,
            tx.read_boot_id(),
            authorized=True,
        )

        self.reboot_outcome = install.ACCEPTED

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_ACCEPTED,
        )

    def test_unknown_reboot_cannot_be_archived(self):

        self.reboot_outcome = install.UNKNOWN

        self.run_install()

        with self.assertRaisesRegex(
            install.FirmwareInstallError,
            "^NOT_A_LOCAL_CANCELLATION$",
        ):

            self.installer.archive_local_cancellation(
                authorized=True
            )

        self.assertTrue(
            self.destination.exists()
        )

    def test_unknown_activity_response(self):

        self.installer.activity_check = (
            lambda: True
        )

        result = self.run_install()

        self.assertEqual(
            result.status,
            activity.DEFERRED_ACTIVITY_UNKNOWN,
        )

        self.assert_private()



    def assert_reboot_deferred(self, expected):

        result = self.run_install()

        self.assertEqual(
            result.status,
            expected,
        )

        self.assert_private()

        self.assertEqual(
            self.journal.read()["phase"],
            tx.VERIFIED,
        )

        self.assertNotIn(
            "reboot", self.calls
        )

        self.assertFalse(self.library.locked())
        self.assertFalse(self.pvr.locked())

    def test_initial_shutdown_pending(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.PENDING
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_SHUTDOWN_PENDING"
        )

        self.assertNotIn("refresh", self.calls)

    def test_initial_reboot_inhibited(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.INHIBITED
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_INHIBITED"
        )

    def test_initial_system_busy(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.BUSY
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_SYSTEM_BUSY"
        )

    def test_initial_reboot_not_permitted(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.DENIED
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_NOT_PERMITTED"
        )

    def test_initial_reboot_state_unavailable(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                reboot.UNAVAILABLE
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_STATE_UNAVAILABLE"
        )

    def test_invalid_reboot_check_response(self):

        self.installer.reboot_check = lambda: True

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_STATE_UNAVAILABLE"
        )

    def test_unrecognized_reboot_decision(self):

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                "UNRECOGNIZED"
            )
        )

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_STATE_UNAVAILABLE"
        )

    def test_reboot_check_exception(self):

        def failing():

            raise TimeoutError("test")

        self.installer.reboot_check = failing

        self.assert_reboot_deferred(
            "DEFERRED_REBOOT_STATE_UNAVAILABLE"
        )

    def test_shutdown_changes_before_handoff(self):

        observations = iter((
            reboot.RebootDecision(reboot.READY),
            reboot.RebootDecision(reboot.PENDING),
        ))

        self.installer.reboot_check = (
            lambda: next(observations)
        )

        self.assert_reboot_deferred(
            "DEFERRED_SHUTDOWN_PENDING"
        )

        self.assertIn("refresh", self.calls)
        self.assertIn("flash", self.calls)

    def test_system_busy_before_handoff(self):

        observations = iter((
            reboot.RebootDecision(reboot.READY),
            reboot.RebootDecision(reboot.BUSY),
        ))

        self.installer.reboot_check = (
            lambda: next(observations)
        )

        self.assert_reboot_deferred(
            "DEFERRED_SYSTEM_BUSY"
        )

    def test_reboot_check_holds_maintenance_locks(self):

        observations = []

        def check():

            self.assertTrue(self.library.locked())
            self.assertTrue(self.pvr.locked())

            observations.append(
                self.journal.read()["phase"]
            )

            if observations[-1] == tx.VERIFIED:

                self.assert_private()

            else:

                self.assertTrue(
                    self.destination.exists()
                )

            return reboot.RebootDecision(
                reboot.READY
            )

        self.installer.reboot_check = check

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_ACCEPTED,
        )

        self.assertEqual(
            observations,
            [
                tx.VERIFIED,
                tx.VERIFIED,
                tx.STAGED,
                tx.STAGED,
                tx.REBOOT_PENDING,
            ],
        )

        self.assertEqual(
            self.calls.count("reboot"),
            1,
        )



    def observe_reboot_states(self, states):

        observations = iter(states)

        self.installer.reboot_check = (
            lambda: reboot.RebootDecision(
                next(observations)
            )
        )

    def assert_uncertain_native_handoff(self):

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertEqual(
            self.journal.read()["reason"],
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertTrue(self.destination.exists())

        self.assertFalse(self.path.exists())

        self.assertNotIn("reboot", self.calls)

    def test_external_shutdown_after_handoff(self):

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.PENDING,
        ))

        self.assert_uncertain_native_handoff()

    def test_unknown_system_state_after_handoff(self):

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.UNAVAILABLE,
        ))

        self.assert_uncertain_native_handoff()

    def test_external_shutdown_before_reboot_intent(self):

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.PENDING,
        ))

        self.assert_uncertain_native_handoff()

    def test_external_shutdown_after_reboot_intent(self):

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.PENDING,
        ))

        self.assert_uncertain_native_handoff()

    def test_inhibitor_after_handoff_recovers_candidate(self):

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.INHIBITED,
            reboot.INHIBITED,
        ))

        result = self.run_install()

        self.assertEqual(
            result.status,
            "LOCAL_CANCELLATION_COMPLETE",
        )

        self.assert_private()
        self.assertNotIn("reboot", self.calls)

    def test_activity_cancellation_during_shutdown(self):

        self.busy_at = 3

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.PENDING,
        ))

        self.assert_uncertain_native_handoff()

    def test_rejected_request_during_external_shutdown(self):

        self.reboot_outcome = install.REJECTED

        self.observe_reboot_states((
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.READY,
            reboot.PENDING,
        ))

        result = self.run_install()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertTrue(self.destination.exists())

        self.assertEqual(
            self.journal.read()["reason"],
            install.REBOOT_REQUEST_UNKNOWN,
        )

        self.assertEqual(
            self.calls.count("reboot"),
            1,
        )


if __name__ == "__main__":
    unittest.main()
