# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from unittest.mock import patch

from lib import firmware_candidates as candidates
from lib import firmware_package as package
from lib import firmware_policy as policy
from lib import firmware_prepare as prepare
from lib import firmware_transaction as tx
from lib import firmware_transport as transport
from lib import firmware_version as version

import test_firmware_resume as resume_tests


class FirmwarePrepareTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            resume_tests.FirmwareResumeTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager

        self.release = self.lab.lab.release

        self.publication = (
            self.release.publication
        )

        self.raw_package = (
            self.lab.path.read_bytes()
        )

        self.journal.advance(
            tx.VERIFIED,
            tx.CANCELLED,
            "LABORATORY_TEST",
            authorized=True,
        )

        self.lab.run_resume()

        self.assertFalse(
            self.journal.path.exists()
        )

        self.registry = (
            candidates.CandidateRegistry(
                self.manager
            )
        )

        self.download_calls = 0

        self.abort = False

        self.preparer = prepare.FirmwarePrepare(
            self.journal,
            download_provider=self.download,
            abort_requested=lambda: self.abort,
        )

    def create_candidate(
        self,
        *,
        raw=None,
        ready=True,
    ):

        directory = self.registry.create(
            "package",
            self.publication.package.filename,
        )

        path = (
            directory
            / self.publication.package.filename
        )

        path.write_bytes(
            self.raw_package
            if raw is None
            else raw
        )

        path.chmod(0o600)

        if ready:

            self.registry.mark_ready(
                directory.name
            )

        return path

    def download(
        self,
        release,
        local_identity,
        addon_version,
    ):

        self.download_calls += 1

        path = self.create_candidate()

        validation = package.validate_package(
            path,
            release.publication,
        )

        return transport.DownloadedFirmware(
            path=path,
            publication=release.publication,
            validation=validation,
        )

    def run_prepare(
        self,
        *,
        release=None,
        authorized=True,
        addon_version="2.3.11",
    ):

        return self.preparer.prepare(
            self.release
            if release is None
            else release,
            version.FirmwareIdentity(
                "21.2.5"
            ),
            addon_version,
            authorized=authorized,
        )

    def assert_native_empty(self):

        self.assertEqual(
            list(
                self.manager.update_directory
                .iterdir()
            ),
            [],
        )

    def test_requires_authorization(self):

        with self.assertRaises(
            prepare.FirmwarePrepareError
        ):

            self.run_prepare(
                authorized=False
            )

        self.assertEqual(
            self.download_calls, 0
        )

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                prepare.FirmwarePrepareError
            ):

                prepare.FirmwarePrepare(
                    self.journal,
                    download_provider=self.download,
                    abort_requested=lambda: False,
                )

    def test_download_prepared(self):

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PREPARED_DOWNLOADED,
        )

        self.assertTrue(result.prepared)

        self.assertEqual(
            self.download_calls, 1
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.VERIFIED,
        )

        self.assertTrue(
            result.candidate.exists()
        )

        self.assert_native_empty()

    def test_reuses_verified_candidate(self):

        path = self.create_candidate()

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PREPARED_REUSED,
        )

        self.assertEqual(
            result.candidate, path
        )

        self.assertEqual(
            self.download_calls, 0
        )

        self.assert_native_empty()

    def test_corrupted_candidate_not_reused(self):

        path = self.create_candidate(
            raw=b"invalid"
        )

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PREPARED_DOWNLOADED,
        )

        self.assertNotEqual(
            result.candidate,
            path,
        )

        self.assertEqual(
            path.read_bytes(),
            b"invalid",
        )

    def test_unknown_candidate_content_preserved(self):

        path = self.create_candidate()

        marker = path.parent / "unknown"

        marker.write_bytes(b"preserve")

        result = self.run_prepare()

        self.assertNotEqual(
            result.candidate,
            path,
        )

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

    def test_disabled_release_observed(self):

        data = self.lab.lab.lab.lab.data.copy()

        data["release_sequence"] = 2
        data["enabled"] = False

        newer = (
            self.lab.lab.lab.lab.sign(data)
        )

        result = self.run_prepare(
            release=newer
        )

        self.assertEqual(
            result.status,
            "RELEASE_DISABLED",
        )

        self.assertEqual(
            self.download_calls,
            0,
        )

        self.assertEqual(
            self.journal.registry.read()[
                "highest_sequence"
            ],
            2,
        )

    def test_old_director_blocks_download(self):

        result = self.run_prepare(
            addon_version="2.3.10"
        )

        self.assertEqual(
            result.status,
            "DIRECTOR_UPDATE_REQUIRED",
        )

        self.assertEqual(
            self.download_calls, 0
        )

    def test_failed_package_blocks_reuse(self):

        self.create_candidate()

        self.journal.registry.record_failure(
            self.release,
            self.journal.key,
            authorized=True,
        )

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PACKAGE_BLOCKED,
        )

        self.assertEqual(
            self.download_calls, 0
        )

        self.assertFalse(
            self.journal.path.exists()
        )

    def test_abort_blocks_preparation(self):

        self.abort = True

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.DEFERRED_ABORT,
        )

        self.assertEqual(
            self.download_calls, 0
        )

    def test_unknown_abort_blocks_preparation(self):

        self.abort = None

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.DEFERRED_ABORT,
        )

    def test_abort_after_download_preserves_candidate(self):

        original = self.preparer.download_provider

        def download(*args):

            downloaded = original(*args)

            self.abort = True

            return downloaded

        self.preparer.download_provider = (
            download
        )

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.DEFERRED_ABORT,
        )

        self.assertFalse(
            self.journal.path.exists()
        )

        self.abort = False

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PREPARED_REUSED,
        )

        self.assertEqual(
            self.download_calls, 1
        )

    def test_active_transaction_blocks_preparation(self):

        self.run_prepare()

        with self.assertRaisesRegex(
            prepare.FirmwarePrepareError,
            "^ACTIVE_TRANSACTION_EXISTS$",
        ):

            self.run_prepare()

        self.assertEqual(
            self.download_calls, 1
        )

    def test_unknown_update_content_preserved(self):

        marker = (
            self.manager.update_directory
            / "unknown.tar"
        )

        marker.write_bytes(b"preserve")

        with self.assertRaises(Exception):

            self.run_prepare()

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

        self.assertEqual(
            self.download_calls, 0
        )

    def test_disposable_candidate_cleaned(self):

        path = self.create_candidate()

        self.registry.mark_disposable(
            path.parent.name,
            authorized=True,
        )

        removed = (
            self.preparer.cleanup_disposable()
        )

        self.assertIn(
            path.parent.name,
            removed,
        )

        self.assertFalse(
            path.parent.exists()
        )

        self.assert_native_empty()

    def test_current_boot_transfer_preserved(self):

        path = self.create_candidate(
            ready=False
        )

        removed = (
            self.preparer.cleanup_disposable()
        )

        self.assertNotIn(
            path.parent.name,
            removed,
        )

        self.assertTrue(path.exists())

    def test_candidate_capacity_blocks_download(self):

        for number in range(
            prepare.MAX_REGISTERED_CANDIDATES
        ):

            directory = (
                self.manager.workspace
                / ("unknown-" + str(number))
            )

            directory.mkdir()

        result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.DEFERRED_CANDIDATE_CAPACITY,
        )

        self.assertEqual(
            self.download_calls, 0
        )

    def test_reuse_allowed_at_capacity(self):

        path = self.create_candidate()

        with patch.object(
            prepare,
            "MAX_REGISTERED_CANDIDATES",
            1,
        ):

            result = self.run_prepare()

        self.assertEqual(
            result.status,
            prepare.PREPARED_REUSED,
        )

        self.assertEqual(
            result.candidate, path
        )

    def test_invalid_download_result_rejected(self):

        self.preparer.download_provider = (
            lambda *args: None
        )

        with self.assertRaisesRegex(
            prepare.FirmwarePrepareError,
            "^INVALID_DOWNLOAD_RESULT$",
        ):

            self.run_prepare()

        self.assertFalse(
            self.journal.path.exists()
        )

        self.assert_native_empty()

    def test_recovered_candidate_reused(self):

        first = self.run_prepare()

        # Utilizar el candidato registrado por la
        # transaccion actual, no el fixture original.

        data = self.journal.read()

        path = self.journal.candidate_path(data)

        self.assertEqual(
            path,
            first.candidate,
        )

        self.journal.advance(
            tx.VERIFIED,
            tx.HANDOFF_INTENT,
            "LABORATORY_TEST",
            authorized=True,
        )

        self.manager.handoff(
            path,
            self.publication,
            authorized=True,
        )

        self.assertEqual(
            self.lab.resume.io.decision(),
            "RECOVER_STAGED_PACKAGE",
        )

        self.lab.resume.io.adopt_staged_package(
            authorized=True
        )

        self.assertEqual(
            self.journal.read()["phase"],
            tx.STAGED,
        )

        recovered = self.lab.run_resume()

        self.assertEqual(
            recovered.candidate,
            first.candidate,
        )

        second = self.run_prepare()

        self.assertEqual(
            second.status,
            prepare.PREPARED_REUSED,
        )

        self.assertEqual(
            self.download_calls, 1
        )

        self.assert_native_empty()


if __name__ == "__main__":
    unittest.main()
