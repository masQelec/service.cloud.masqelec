# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from unittest.mock import patch

from lib import firmware_candidates as candidates
from lib import firmware_package as package
from lib import firmware_policy as policy
from lib import firmware_signature as signature
from lib import firmware_storage as storage
from lib import firmware_transport as transport

import test_firmware_transport as fixtures


class FirmwareTransferRecoveryTests(unittest.TestCase):

    def setUp(self):

        self.lab = fixtures.FirmwareTransportTests()

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.manager = self.lab.manager

        self.registry = candidates.CandidateRegistry(
            self.manager
        )

    def assert_empty(self):

        self.assertEqual(
            self.registry.inventory(),
            {},
        )

        self.assertEqual(
            list(
                self.manager.update_directory.iterdir()
            ),
            [],
        )

    def transfer(self, source, **overrides):

        options = {
            "max_bytes": 4096,
            "timeout_seconds": 5,
            "abort_requested": lambda: False,
        }

        options.update(overrides)

        return transport.registered_transfer(
            self.registry,
            self.lab.transport,
            "manifest",
            policy.MANIFEST_NAME,
            source,
            **options,
        )

    def test_repeated_failed_transfers_do_not_fill_capacity(self):

        with self.manager.locked():

            for _ in range(12):

                with self.assertRaises(
                    transport.FirmwareTransportError
                ):

                    self.transfer("test:failure")

                self.assert_empty()

    def test_timeout_removes_stopped_transfer(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "TRANSFER_TIMEOUT",
            ):

                self.transfer(
                    "test:slow",
                    timeout_seconds=1,
                )

            self.assert_empty()

    def test_oversized_download_removed(self):

        with self.manager.locked():

            with self.assertRaises(
                transport.FirmwareTransportError
            ):

                self.transfer("test:large")

            self.assert_empty()

    def test_zero_byte_download_removed(self):

        with self.manager.locked():

            with self.assertRaises(
                transport.FirmwareTransportError
            ):

                self.transfer("test:empty")

            self.assert_empty()

    def test_unknown_output_preserved(self):

        with self.manager.locked():

            with self.assertRaises(
                transport.FirmwareTransportError
            ):

                self.transfer("test:extra")

            inventory = self.registry.inventory()

            self.assertEqual(len(inventory), 1)

            name = next(iter(inventory))

            self.assertEqual(
                inventory[name],
                candidates.TRANSFERRING,
            )

            self.assertTrue(
                (
                    self.manager.workspace
                    / name
                    / "unexpected"
                ).exists()
            )

    def test_unproven_failure_preserved(self):

        with self.manager.locked():

            with patch.object(
                self.lab.transport,
                "transfer",
                side_effect=(
                    transport.FirmwareTransportError(
                        "UNKNOWN_PROCESS_STATE"
                    )
                ),
            ):

                with self.assertRaises(
                    transport.FirmwareTransportError
                ):

                    self.transfer("test:failure")

            self.assertEqual(
                list(self.registry.inventory().values()),
                [candidates.TRANSFERRING],
            )

    def test_invalid_signature_leaves_no_metadata(self):

        self.lab.publish()

        path = self.lab.remote_path(
            transport.remote_source(
                fixtures.NG,
                "signature",
            )
        )

        path.write_bytes(b"x" * 64)

        with self.manager.locked():

            with self.assertRaises(
                signature.FirmwareSignatureError
            ):

                self.lab.fetch()

            self.assert_empty()

    def test_missing_manifest_repeatedly(self):

        with self.manager.locked():

            for _ in range(10):

                with self.assertRaises(
                    transport.FirmwareTransportError
                ):

                    self.lab.fetch()

                self.assert_empty()

    def test_missing_signature_repeatedly(self):

        self.lab.publish()

        path = self.lab.remote_path(
            transport.remote_source(
                fixtures.NG,
                "signature",
            )
        )

        path.unlink()

        with self.manager.locked():

            for _ in range(10):

                with self.assertRaises(
                    transport.FirmwareTransportError
                ):

                    self.lab.fetch()

                self.assert_empty()

    def test_corrupted_download_does_not_accumulate(self):

        publication = self.lab.publish()

        path = self.lab.remote_path(
            transport.remote_source(
                fixtures.NG,
                "package",
                publication,
            )
        )

        with path.open("r+b") as stream:

            stream.write(b"BAD")

        with self.manager.locked():

            release = self.lab.fetch()

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                for _ in range(10):

                    with self.assertRaises(
                        package.FirmwarePackageError
                    ):

                        self.lab.download(release)

                    self.assert_empty()

    def test_package_capacity_reserved(self):

        with self.manager.locked():

            for index in range(
                policy.MAX_REGISTERED_CANDIDATES - 2
            ):

                self.registry.create(
                    "package",
                    "CoreELEC-test-%d.tar" % index,
                )

            with self.assertRaisesRegex(
                candidates.FirmwareCandidateError,
                "CANDIDATE_CAPACITY_EXHAUSTED",
            ):

                self.registry.create(
                    "package",
                    "CoreELEC-extra.tar",
                )

            self.registry.create(
                "manifest",
                policy.MANIFEST_NAME,
            )

            self.registry.create(
                "signature",
                policy.SIGNATURE_NAME,
            )

            self.assertEqual(
                len(self.registry.inventory()),
                policy.MAX_REGISTERED_CANDIDATES,
            )

    def test_fetch_with_six_existing_packages(self):

        self.lab.publish()

        with self.manager.locked():

            for index in range(6):

                filename = (
                    "CoreELEC-test-%d.tar" % index
                )

                directory = self.registry.create(
                    "package",
                    filename,
                )

                path = directory / filename

                path.write_bytes(b"preserve")
                path.chmod(0o600)

                self.registry.mark_ready(
                    directory.name
                )

            original = self.registry.inventory()

            release = self.lab.fetch()

            self.assertEqual(
                release.publication.target,
                fixtures.NG,
            )

            self.assertEqual(
                self.registry.inventory(),
                original,
            )

    def test_preexisting_unknown_directory_preserved(self):

        with self.manager.locked():

            unknown = self.manager.new_candidate()

            with self.assertRaises(
                transport.FirmwareTransportError
            ):

                self.transfer("test:failure")

            self.assertTrue(unknown.exists())

            self.assertEqual(
                len(self.registry.inventory()), 1
            )



    def test_abort_before_candidate_creation(self):

        with self.manager.locked():

            with patch.object(
                transport.subprocess,
                "Popen",
            ) as process:

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "TRANSFER_CANCELLED",
                ):

                    self.transfer(
                        "test:slow",
                        abort_requested=lambda: True,
                    )

                process.assert_not_called()

            self.assert_empty()

    def test_abort_after_candidate_creation(self):

        calls = 0

        def abort():

            nonlocal calls

            calls += 1

            return calls >= 2

        with self.manager.locked():

            with patch.object(
                transport.subprocess,
                "Popen",
            ) as process:

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "TRANSFER_CANCELLED",
                ):

                    self.transfer(
                        "test:slow",
                        abort_requested=abort,
                    )

                process.assert_not_called()

            self.assert_empty()

    def test_repeated_prestart_abort(self):

        with self.manager.locked():

            for _ in range(12):

                calls = iter((False, True))

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "TRANSFER_CANCELLED",
                ):

                    self.transfer(
                        "test:slow",
                        abort_requested=lambda: next(calls),
                    )

                self.assert_empty()

    def test_abort_during_transfer_removes_candidate(self):

        calls = 0

        def abort():

            nonlocal calls

            calls += 1

            return calls >= 5

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "TRANSFER_CANCELLED",
            ):

                self.transfer(
                    "test:slow",
                    abort_requested=abort,
                )

            self.assert_empty()

    def test_process_creation_failure_removed(self):

        with self.manager.locked():

            with patch.object(
                transport.subprocess,
                "Popen",
                side_effect=OSError(
                    "SIMULATED_START_FAILURE"
                ),
            ):

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "TRANSFER_IO_ERROR",
                ):

                    self.transfer("test:slow")

            self.assert_empty()

    def test_uncertain_termination_preserves_candidate(self):

        with self.manager.locked():

            original = transport.terminate_process

            def uncertain(process):

                # Terminar realmente el proceso de prueba,
                # pero simular ausencia de confirmacion.
                original(process)

                raise RuntimeError(
                    "TERMINATION_NOT_CONFIRMED"
                )

            with patch.object(
                transport,
                "terminate_process",
                side_effect=uncertain,
            ):

                with self.assertRaisesRegex(
                    RuntimeError,
                    "TERMINATION_NOT_CONFIRMED",
                ):

                    self.transfer("test:failure")

            inventory = self.registry.inventory()

            self.assertEqual(len(inventory), 1)

            self.assertEqual(
                list(inventory.values()),
                [candidates.TRANSFERRING],
            )

            name = next(iter(inventory))

            self.assertTrue(
                (
                    self.manager.workspace
                    / name
                    / policy.MANIFEST_NAME
                ).exists()
            )

    def test_invalid_abort_before_creation(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "INVALID_ABORT_RESULT",
            ):

                self.transfer(
                    "test:slow",
                    abort_requested=lambda: None,
                )

            self.assert_empty()

    def test_existing_destination_never_discarded(self):

        with self.manager.locked():

            directory = self.registry.create(
                "manifest",
                policy.MANIFEST_NAME,
            )

            destination = (
                directory / policy.MANIFEST_NAME
            )

            destination.write_bytes(b"preserve")
            destination.chmod(0o600)

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "TRANSFER_DIRECTORY_NOT_EMPTY",
            ) as caught:

                self.lab.transport.transfer(
                    "test:failure",
                    destination,
                    max_bytes=4096,
                    timeout_seconds=5,
                    abort_requested=lambda: False,
                )

            result = transport.discard_known_failed_transfer(
                self.registry,
                directory,
                destination,
                caught.exception,
            )

            self.assertFalse(result)

            self.assertEqual(
                destination.read_bytes(),
                b"preserve",
            )


if __name__ == "__main__":
    unittest.main()
