# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from unittest.mock import patch

from lib import firmware_cycle as cycle
from lib import firmware_install as install
from lib import firmware_policy as policy
from lib import firmware_prepare as prepare
from lib import firmware_resume as resume
from lib import firmware_transaction as tx
from lib import firmware_version as version

import test_firmware_prepare as prepare_tests


class FirmwareCycleTests(unittest.TestCase):

    def setUp(self):

        self.lab = prepare_tests.FirmwarePrepareTests()

        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager

        self.release = self.lab.release

        self.recovery = self.lab.lab.resume
        self.installer = self.lab.lab.lab.installer

        self.identity = version.FirmwareIdentity(
            "21.2.5"
        )

        self.addon_version = "2.3.11"

        self.timestamp = 1000.0
        self.abort = False
        self.remote_calls = 0

        self.coordinator = cycle.FirmwareCycle(
            self.journal,
            preparer=self.lab.preparer,
            recovery=self.recovery,
            installer=self.installer,
            release_provider=self.fetch,
            identity_provider=lambda: self.identity,
            addon_version_provider=lambda: self.addon_version,
            abort_requested=lambda: self.abort,
            clock=lambda: self.timestamp,
        )

    def fetch(self):

        self.remote_calls += 1

        return self.release

    def run_cycle(self):

        # El fixture ya posee el bloqueo exclusivo.
        # Probar aqui el nucleo bajo ese bloqueo.

        self.coordinator.now()

        return self.coordinator.run_locked()

    def advance(self, seconds):

        self.timestamp += seconds

    def assert_native_empty(self):

        self.assertEqual(
            list(self.manager.update_directory.iterdir()),
            [],
        )

    def prepare(self):

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            prepare.PREPARED_DOWNLOADED,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.VERIFIED,
        )

        return result

    def test_requires_authorization(self):

        with self.assertRaises(
            cycle.FirmwareCycleError
        ):

            self.coordinator.run_cycle()

    def test_runtime_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                cycle.FirmwareCycleError
            ):

                self.coordinator.run_cycle(
                    authorized=True
                )

    def test_discovery_prepares_without_installing(self):

        self.prepare()

        self.assert_native_empty()

        self.assertEqual(self.remote_calls, 1)
        self.assertEqual(self.lab.download_calls, 1)

    def test_install_waits_for_next_interval(self):

        self.prepare()

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            cycle.DEFERRED_INTERVAL,
        )

        self.assert_native_empty()

        self.advance(59)

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_INTERVAL,
        )

        self.assert_native_empty()

    def test_install_next_cycle(self):

        self.prepare()

        self.advance(60)

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_ACCEPTED,
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertEqual(self.remote_calls, 1)

    def test_pending_reboot_prevents_discovery(self):

        self.prepare()

        self.advance(60)
        self.run_cycle()

        self.advance(21600)

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            resume.WAITING_REBOOT,
        )

        self.assertEqual(self.remote_calls, 1)

        self.assertEqual(
            self.lab.lab.lab.calls.count("reboot"),
            1,
        )

    def test_remote_failure_retry_interval(self):

        self.release = None

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_REMOTE,
        )

        self.advance(299)

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_INTERVAL,
        )

        self.assertEqual(self.remote_calls, 1)

        self.advance(1)

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_REMOTE,
        )

        self.assertEqual(self.remote_calls, 2)

    def test_up_to_date_waits_six_hours(self):

        self.identity = (
            self.lab.publication.identity
        )

        self.assertEqual(
            self.run_cycle().status,
            "UP_TO_DATE",
        )

        self.advance(21599)

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_INTERVAL,
        )

        self.assertEqual(self.remote_calls, 1)

        self.advance(1)

        self.assertEqual(
            self.run_cycle().status,
            "UP_TO_DATE",
        )

        self.assertEqual(self.remote_calls, 2)

    def test_old_director_blocks_download(self):

        self.addon_version = "2.3.10"

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            "DIRECTOR_UPDATE_REQUIRED",
        )

        self.assertEqual(
            self.lab.download_calls,
            0,
        )

    def test_invalid_identity_blocks_discovery(self):

        self.identity = None

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_LOCAL_IDENTITY,
        )

        self.assertEqual(self.remote_calls, 0)

    def test_invalid_addon_version_blocks(self):

        self.addon_version = "invalid"

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_LOCAL_IDENTITY,
        )

        self.assertEqual(self.remote_calls, 0)

    def test_abort_blocks_discovery(self):

        self.abort = True

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_ABORT,
        )

        self.assertEqual(self.remote_calls, 0)

    def test_unknown_abort_blocks(self):

        self.abort = None

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_ABORT,
        )

    def test_abort_after_fetch(self):

        def fetch():

            self.abort = True

            return self.release

        self.coordinator.release_provider = fetch

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_ABORT,
        )

        self.assertEqual(
            self.lab.download_calls,
            0,
        )

    def test_unknown_native_file_blocks_discovery(self):

        marker = (
            self.manager.update_directory / "unknown.tar"
        )

        marker.write_bytes(b"preserve")

        with self.assertRaises(Exception):

            self.run_cycle()

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

        self.assertEqual(self.remote_calls, 0)

    def test_recovery_precedes_remote_query(self):

        self.prepare()

        data = self.journal.read()

        path = self.journal.candidate_path(data)

        self.journal.advance(
            tx.VERIFIED,
            tx.HANDOFF_INTENT,
            "LABORATORY_TEST",
            authorized=True,
        )

        self.manager.handoff(
            path,
            self.lab.publication,
            authorized=True,
        )

        self.recovery.io.adopt_staged_package(
            authorized=True
        )

        self.advance(60)

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            resume.CANDIDATE_RECOVERED,
        )

        self.assertEqual(self.remote_calls, 1)

        self.assert_native_empty()

        self.advance(60)

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            prepare.PREPARED_REUSED,
        )

        self.assertEqual(self.lab.download_calls, 1)
        self.assertEqual(self.remote_calls, 2)

    def test_corrupted_journal_preserved(self):

        self.prepare()

        self.journal.path.write_bytes(
            b"invalid"
        )

        with self.assertRaises(Exception):

            self.run_cycle()

        self.assertEqual(
            self.journal.path.read_bytes(),
            b"invalid",
        )

        self.assertEqual(self.remote_calls, 1)

    def test_clock_regression_rejected(self):

        self.coordinator.now()

        self.timestamp -= 1

        with self.assertRaisesRegex(
            cycle.FirmwareCycleError,
            "MONOTONIC_CLOCK_REGRESSION",
        ):

            self.coordinator.now()

    def test_invalid_clock_rejected(self):

        self.timestamp = float("nan")

        with self.assertRaises(
            cycle.FirmwareCycleError
        ):

            self.coordinator.now()

    def test_public_cycle_uses_exclusive_lock(self):

        # El bloqueo que posee el fixture impide
        # adquirir otro bloqueo desde el coordinador.

        result = self.coordinator.run_cycle(
            authorized=True
        )

        self.assertEqual(
            result.status,
            cycle.CYCLE_ERROR,
        )

        self.assertEqual(self.remote_calls, 0)


if __name__ == "__main__":
    unittest.main()
