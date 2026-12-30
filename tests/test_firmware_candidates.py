# -*- coding: utf-8 -*-

import os
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from pathlib import Path
from unittest.mock import patch

from lib import firmware_candidates as candidates
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transaction as tx

import test_firmware_transport as transport_tests
import test_firmware_transaction as tx_tests


class FirmwareCandidateTests(unittest.TestCase):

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

        self.registry = (
            candidates.CandidateRegistry(
                self.manager
            )
        )

    def create(self):

        return self.registry.create(
            "manifest",
            "manifest.json",
        )

    def make_ready(self):

        directory = self.create()

        path = directory / "manifest.json"
        path.write_bytes(b"test")
        path.chmod(0o600)

        self.registry.mark_ready(
            directory.name
        )

        return directory, path

    def disposable(self, directory):

        return self.registry.mark_disposable(
            directory.name,
            authorized=True,
        )

    def cleanup(self, directory):

        return self.registry.cleanup(
            directory.name,
            authorized=True,
        )

    def test_missing_candidate_without_history_is_preserved(self):
        directory, path = self.make_ready()
        path.unlink()
        directory.rmdir()
        journal = tx.FirmwareTransaction(self.manager, "Amlogic-ng.arm", b"test")
        self.assertEqual(self.registry.cleanup_completed(journal), ())
        self.assertEqual(self.registry.read(directory.name)["phase"], candidates.READY)

    def test_create_registered_candidate(self):

        directory = self.create()

        result = self.registry.read(
            directory.name
        )

        self.assertEqual(
            result["phase"],
            candidates.TRANSFERRING,
        )

        self.assertEqual(
            result["inode"],
            directory.stat().st_ino,
        )

        self.assertEqual(
            list(directory.iterdir()),
            [],
        )

    def test_private_registry_permissions(self):

        directory = self.create()

        record = self.registry.record_path(
            directory.name
        )

        self.assertEqual(
            record.stat().st_mode & 0o777,
            0o600,
        )

    def test_invalid_filename(self):

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.registry.create(
                "package",
                "../outside.tar",
            )

    def test_ready_candidate(self):

        directory, path = self.make_ready()

        self.assertEqual(
            self.registry.read(
                directory.name
            )["phase"],
            candidates.READY,
        )

        self.assertTrue(path.exists())

    def test_ready_requires_output(self):

        directory = self.create()

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.registry.mark_ready(
                directory.name
            )

    def test_disposal_requires_authorization(self):

        directory, path = self.make_ready()

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.registry.mark_disposable(
                directory.name
            )

        self.assertTrue(path.exists())

    def test_cleanup_requires_authorization(self):

        directory, path = self.make_ready()

        self.disposable(directory)

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.registry.cleanup(
                directory.name
            )

        self.assertTrue(path.exists())

    def test_ready_candidate_not_removed(self):

        directory, path = self.make_ready()

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^CANDIDATE_NOT_DISPOSABLE$",
        ):

            self.cleanup(directory)

        self.assertTrue(path.exists())

    def test_disposable_candidate_removed(self):

        directory, path = self.make_ready()

        self.disposable(directory)

        self.assertEqual(
            self.cleanup(directory),
            "CANDIDATE_REMOVED",
        )

        self.assertFalse(directory.exists())

        self.assertFalse(
            self.registry.record_path(
                directory.name
            ).exists()
        )

    def test_same_boot_transfer_preserved(self):

        directory = self.create()

        path = directory / "manifest.json"
        path.write_bytes(b"partial")
        path.chmod(0o600)

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^TRANSFER_MAY_STILL_BE_RUNNING$",
        ):

            self.disposable(directory)

        self.assertTrue(path.exists())

    def test_previous_boot_transfer_removed(self):

        directory = self.create()

        path = directory / "manifest.json"
        path.write_bytes(b"partial")
        path.chmod(0o600)

        with patch.object(
            candidates,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            self.disposable(directory)

            self.cleanup(directory)

        self.assertFalse(directory.exists())

    def test_unregistered_directory_preserved(self):

        directory = self.manager.new_candidate()

        (directory / "important").write_bytes(
            b"preserve"
        )

        result = self.registry.inventory()

        self.assertEqual(
            result[directory.name],
            "UNREGISTERED_PRESERVED",
        )

        self.assertTrue(directory.exists())

    def test_unknown_entry_preserved(self):

        directory, path = self.make_ready()

        unknown = directory / "unknown"
        unknown.write_bytes(b"preserve")

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^UNKNOWN_CANDIDATE_ENTRY$",
        ):

            self.disposable(directory)

        self.assertTrue(path.exists())

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

    def test_symlink_preserved(self):

        directory, path = self.make_ready()

        outside = self.base / "outside"

        path.rename(outside)
        path.symlink_to(outside)

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^UNSAFE_CANDIDATE_ENTRY$",
        ):

            self.disposable(directory)

        self.assertTrue(path.is_symlink())

        self.assertEqual(
            outside.read_bytes(),
            b"test",
        )

    def test_hardlink_preserved(self):

        directory, path = self.make_ready()

        outside = self.base / "outside"

        os.link(path, outside)

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.disposable(directory)

        self.assertTrue(path.exists())
        self.assertTrue(outside.exists())

    def test_replaced_directory_preserved(self):

        directory, path = self.make_ready()

        original = self.base / "original"

        directory.rename(original)
        directory.mkdir(mode=0o700)

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^CANDIDATE_DIRECTORY_REPLACED$",
        ):

            self.disposable(directory)

        self.assertTrue(original.exists())
        self.assertTrue(directory.exists())

    def test_corrupted_record_preserved(self):

        directory, path = self.make_ready()

        record = self.registry.record_path(
            directory.name
        )

        record.write_bytes(b"invalid")

        with self.assertRaises(
            state.FirmwareStateError
        ):

            self.cleanup(directory)

        self.assertTrue(path.exists())

    def test_unknown_entry_after_disposal(self):

        directory, path = self.make_ready()

        self.disposable(directory)

        unknown = directory / "unknown"
        unknown.touch()

        with self.assertRaises(
            candidates.FirmwareCandidateError
        ):

            self.cleanup(directory)

        self.assertTrue(path.exists())
        self.assertTrue(unknown.exists())

    def test_cleanup_sync_failure_recoverable(self):

        directory, path = self.make_ready()

        self.disposable(directory)

        original_sync = storage.sync_directory

        def failing_sync(value):

            if value == self.manager.workspace:

                raise OSError("test")

            return original_sync(value)

        with patch.object(
            storage,
            "sync_directory",
            side_effect=failing_sync,
        ):

            with self.assertRaises(OSError):

                self.cleanup(directory)

        self.assertFalse(directory.exists())

        self.assertTrue(
            self.registry.record_path(
                directory.name
            ).exists()
        )

        self.assertEqual(
            self.cleanup(directory),
            "CANDIDATE_REMOVED",
        )

    def test_native_update_directory_untouched(self):

        unknown = self.update / "unknown.tar"
        unknown.write_bytes(b"preserve")

        directory, path = self.make_ready()

        self.disposable(directory)
        self.cleanup(directory)

        self.assertEqual(
            unknown.read_bytes(),
            b"preserve",
        )

    def test_lock_required(self):

        other = storage.FirmwareWorkspace(
            self.manager.root,
            self.update,
            laboratory=True,
        )

        registry = (
            candidates.CandidateRegistry(other)
        )

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            registry.inventory()


class FirmwareCandidateIntegrationTests(
    unittest.TestCase
):

    def test_successful_metadata_cleanup(self):

        lab = (
            transport_tests.FirmwareTransportTests()
        )

        self.addCleanup(lab.doCleanups)
        lab.setUp()

        expected = lab.publish()

        with lab.manager.locked():

            release = lab.fetch()

            self.assertEqual(
                release.publication,
                expected,
            )

            self.assertEqual(
                list(
                    lab.manager.workspace.iterdir()
                ),
                [],
            )

            registry = (
                candidates.CandidateRegistry(
                    lab.manager
                )
            )

            self.assertEqual(
                registry.inventory(),
                {},
            )

    def test_downloaded_firmware_registered(self):

        lab = (
            transport_tests.FirmwareTransportTests()
        )

        self.addCleanup(lab.doCleanups)
        lab.setUp()

        lab.publish()

        with lab.manager.locked():

            release = lab.fetch()

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                downloaded = lab.download(
                    release
                )

            registry = (
                candidates.CandidateRegistry(
                    lab.manager
                )
            )

            data = registry.read(
                downloaded.path.parent.name
            )

            self.assertEqual(
                data["phase"],
                candidates.READY,
            )

            self.assertEqual(
                data["kind"],
                "package",
            )

            self.assertTrue(
                downloaded.path.exists()
            )

    def test_completed_history_retires_only_consumed_candidate(self):
        lab = tx_tests.FirmwareTransactionTests()
        self.addCleanup(lab.doCleanups)
        lab.setUp()
        registry = candidates.CandidateRegistry(lab.manager)
        directory = registry.create("package", lab.path.name)
        destination = directory / lab.path.name
        lab.path.rename(destination)
        registry.mark_ready(directory.name)
        data = lab.journal.begin(destination, lab.release, tx.read_boot_id(), authorized=True)
        for previous, following in (
            (tx.VERIFIED, tx.HANDOFF_INTENT),
            (tx.HANDOFF_INTENT, tx.STAGED),
            (tx.STAGED, tx.REBOOT_PENDING),
            (tx.REBOOT_PENDING, tx.POST_BOOT_VERIFY),
            (tx.POST_BOOT_VERIFY, tx.COMPLETED),
        ):
            data = lab.journal.advance(previous, following, "FIRMWARE_AND_SERVICES_VERIFIED", authorized=True)
        history = storage.create_private_directory(lab.manager.state / "history")
        state.atomic_write_state(history / (data["transaction_id"] + ".json"), data, create=True)
        self.assertEqual(registry.cleanup_completed(lab.journal), ())
        lab.journal.path.unlink()
        self.assertEqual(registry.cleanup_completed(lab.journal), ())
        self.assertTrue(destination.exists())
        destination.unlink()
        directory.rmdir()
        self.assertEqual(registry.cleanup_completed(lab.journal), (directory.name,))
        self.assertFalse(registry.record_path(directory.name).exists())
        self.assertTrue((history / (data["transaction_id"] + ".json")).exists())
        self.assertEqual(registry.cleanup_completed(lab.journal), ())

    def test_active_transaction_protected(self):

        lab = tx_tests.FirmwareTransactionTests()

        self.addCleanup(lab.doCleanups)
        lab.setUp()

        registry = candidates.CandidateRegistry(
            lab.manager
        )

        directory = registry.create(
            "package",
            lab.path.name,
        )

        destination = directory / lab.path.name

        lab.path.rename(destination)

        registry.mark_ready(
            directory.name
        )

        lab.journal.begin(
            destination,
            lab.release,
            tx.read_boot_id(),
            authorized=True,
        )

        with self.assertRaisesRegex(
            candidates.FirmwareCandidateError,
            "^ACTIVE_TRANSACTION_CANDIDATE$",
        ):

            registry.mark_disposable(
                directory.name,
                authorized=True,
            )

        self.assertTrue(destination.exists())


if __name__ == "__main__":
    unittest.main()
