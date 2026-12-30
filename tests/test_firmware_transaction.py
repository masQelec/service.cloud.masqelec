# -*- coding: utf-8 -*-

import hashlib
import subprocess
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from pathlib import Path
from unittest.mock import patch

from lib import firmware_manifest as manifest
from lib import firmware_package as package
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx
from lib import firmware_transport as transport

import test_firmware_package as package_tests

from test_firmware_manifest import encode, NG


class FirmwareTransactionTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)

        self.update = self.base / ".update"
        self.update.mkdir(mode=0o700)

        self.manager = storage.FirmwareWorkspace(
            self.base / "firmware",
            self.update,
            laboratory=True,
        )

        self.manager.initialize()

        self.lock = self.manager.locked()
        self.lock.__enter__()

        self.addCleanup(
            self.lock.__exit__,
            None,
            None,
            None,
        )

        self.private = self.base / "private.pem"
        self.public = self.base / "public.pem"

        self.openssl(
            "genpkey",
            "-algorithm", "ED25519",
            "-out", str(self.private),
        )

        self.openssl(
            "pkey",
            "-in", str(self.private),
            "-pubout",
            "-out", str(self.public),
        )

        self.key = self.public.read_bytes()

        self.journal = tx.FirmwareTransaction(
            self.manager,
            NG,
            self.key,
        )

        self.journal.registry.initialize(
            authorized=True
        )

        self.boot = str(uuid.uuid4())

        directory = self.manager.new_candidate()

        builder = (
            package_tests.FirmwarePackageTests()
        )

        builder.folder = directory

        self.path, self.data = builder.build()

        self.path.chmod(0o600)

        self.release = self.sign(self.data)

        self.journal.registry.observe(
            self.release,
            self.key,
        )

    @staticmethod
    def openssl(*arguments):

        subprocess.run(
            ["/usr/bin/openssl", *arguments],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=30,
        )

    def sign(self, data):

        raw = encode(data)

        source = self.base / "manifest.json"
        signed = self.base / "manifest.sig"

        source.write_bytes(raw)

        self.openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(self.private),
            "-rawin",
            "-in", str(source),
            "-out", str(signed),
        )

        return transport.AuthenticatedRelease(
            manifest.parse_manifest(raw, NG),
            raw,
            signed.read_bytes(),
        )

    def begin(self):

        return self.journal.begin(
            self.path,
            self.release,
            self.boot,
            authorized=True,
        )

    def advance(self, current, destination):

        return self.journal.advance(
            current,
            destination,
            "LABORATORY_TEST",
            authorized=True,
        )

    def test_boot_id(self):

        self.assertTrue(
            tx.validate_uuid(
                tx.read_boot_id()
            )
        )

    def test_invalid_boot_id(self):

        path = self.base / "boot-id"
        path.write_text("invalid")

        with self.assertRaises(
            tx.FirmwareTransactionError
        ):

            tx.read_boot_id(path)

    def test_begin_verified(self):

        result = self.begin()

        self.assertEqual(
            result["phase"],
            tx.VERIFIED,
        )

        self.assertEqual(
            result["origin_boot_id"],
            self.boot,
        )

        self.assertEqual(
            result["manifest_sha256"],
            hashlib.sha256(
                self.release.raw_manifest
            ).hexdigest(),
        )

    def test_begin_requires_authorization(self):

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_NOT_AUTHORIZED$",
        ):

            self.journal.begin(
                self.path,
                self.release,
                self.boot,
            )

    def test_begin_requires_valid_package(self):

        with self.path.open("r+b") as stream:

            stream.write(b"BAD")

        with self.assertRaises(
            package.FirmwarePackageError
        ):

            self.begin()

        self.assertFalse(
            self.journal.path.exists()
        )

    def test_duplicate_transaction_rejected(self):

        first = self.begin()

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_ALREADY_EXISTS$",
        ):

            self.begin()

        self.assertEqual(
            first,
            self.journal.read(),
        )

    def test_read_missing_transaction(self):

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_NOT_FOUND$",
        ):

            self.journal.read()

    def test_persistent_reopen(self):

        expected = self.begin()

        reopened = tx.FirmwareTransaction(
            self.manager,
            NG,
            self.key,
        )

        self.assertEqual(
            reopened.read(),
            expected,
        )

    def test_private_permissions(self):

        self.begin()

        self.assertEqual(
            self.journal.path.stat().st_mode
            & 0o777,
            0o600,
        )

    def test_invalid_transition(self):

        self.begin()

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^INVALID_TRANSACTION_TRANSITION$",
        ):

            self.advance(
                tx.VERIFIED,
                tx.COMPLETED,
            )

    def test_transition_requires_authorization(self):

        self.begin()

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSITION_NOT_AUTHORIZED$",
        ):

            self.journal.advance(
                tx.VERIFIED,
                tx.HANDOFF_INTENT,
                "TEST",
            )

    def test_stale_transition_rejected(self):

        self.begin()

        self.advance(
            tx.VERIFIED,
            tx.HANDOFF_INTENT,
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_PHASE_CHANGED$",
        ):

            self.advance(
                tx.VERIFIED,
                tx.CANCELLED,
            )

    def test_full_lifecycle(self):

        self.begin()

        transitions = (
            (
                tx.VERIFIED,
                tx.HANDOFF_INTENT,
            ),
            (
                tx.HANDOFF_INTENT,
                tx.STAGED,
            ),
            (
                tx.STAGED,
                tx.REBOOT_PENDING,
            ),
            (
                tx.REBOOT_PENDING,
                tx.POST_BOOT_VERIFY,
            ),
            (
                tx.POST_BOOT_VERIFY,
                tx.COMPLETED,
            ),
        )

        for current, destination in transitions:

            result = self.advance(
                current,
                destination,
            )

            self.assertEqual(
                result["phase"],
                destination,
            )

    def test_terminal_state_cannot_restart(self):

        self.begin()

        self.advance(
            tx.VERIFIED,
            tx.CANCELLED,
        )

        with self.assertRaises(
            tx.FirmwareTransactionError
        ):

            self.advance(
                tx.CANCELLED,
                tx.VERIFIED,
            )

    def test_revocation_blocks_handoff(self):

        self.begin()

        self.data["release_sequence"] = 2
        self.data["enabled"] = False

        revoked = self.sign(self.data)

        self.journal.registry.observe(
            revoked,
            self.key,
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_RELEASE_NOT_CURRENT$",
        ):

            self.advance(
                tx.VERIFIED,
                tx.HANDOFF_INTENT,
            )

    def test_failed_package_blocks_handoff(self):

        self.begin()

        self.journal.registry.record_failure(
            self.release,
            self.key,
            authorized=True,
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_PACKAGE_BLOCKED$",
        ):

            self.advance(
                tx.VERIFIED,
                tx.HANDOFF_INTENT,
            )

    def test_corrupted_journal_blocks_read(self):

        self.begin()

        self.journal.path.write_bytes(
            b"invalid json"
        )

        with self.assertRaises(
            state.FirmwareStateError
        ):

            self.journal.read()

    def test_modified_manifest_rejected(self):

        data = self.begin()

        data["manifest_sha256"] = "0" * 64

        self.journal.path.write_bytes(
            state.encode_state(data)
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^TRANSACTION_MANIFEST_CHANGED$",
        ):

            self.journal.read()

    def test_candidate_path_traversal_rejected(self):

        data = self.begin()

        data["candidate"] = "../outside"

        self.journal.path.write_bytes(
            state.encode_state(data)
        )

        with self.assertRaisesRegex(
            tx.FirmwareTransactionError,
            "^INVALID_TRANSACTION_CANDIDATE$",
        ):

            self.journal.read()

    def test_candidate_and_destination_paths(self):

        data = self.begin()

        self.assertEqual(
            self.journal.candidate_path(data),
            self.path,
        )

        self.assertEqual(
            self.journal.destination_path(data),
            self.update / self.path.name,
        )

    def test_persistence_failure_blocks_transition(self):

        self.begin()

        before = self.journal.path.read_bytes()

        with patch.object(
            state.os,
            "replace",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.advance(
                    tx.VERIFIED,
                    tx.HANDOFF_INTENT,
                )

        self.assertEqual(
            self.journal.path.read_bytes(),
            before,
        )

    def test_directory_sync_failure_not_success(self):

        self.begin()

        with patch.object(
            state,
            "sync_file_directory",
            side_effect=OSError("test"),
        ):

            with self.assertRaises(
                state.FirmwareStateError
            ):

                self.advance(
                    tx.VERIFIED,
                    tx.HANDOFF_INTENT,
                )

        # Puede existir el nuevo estado, pero no
        # se debe autorizar ninguna entrega.
        self.assertTrue(self.path.exists())

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )

    def test_no_real_handoff(self):

        self.begin()

        self.advance(
            tx.VERIFIED,
            tx.HANDOFF_INTENT,
        )

        self.assertTrue(self.path.exists())

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
