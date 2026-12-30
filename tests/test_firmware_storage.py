# -*- coding: utf-8 -*-

import os
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_manifest as manifest
from lib import firmware_storage as storage

from test_firmware_manifest import encode
import test_firmware_package as package_tests


class FirmwareStorageTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)

        self.update = self.base / ".update"
        self.update.mkdir(mode=0o700)

        self.root = self.base / "firmware"

        self.manager = storage.FirmwareWorkspace(
            self.root,
            self.update,
            laboratory=True,
        )

        self.manager.initialize()

    def build_candidate(self):

        directory = self.manager.new_candidate()

        builder = package_tests.FirmwarePackageTests()
        builder.folder = directory

        path, data = builder.build()

        path.chmod(0o600)

        publication = manifest.parse_manifest(
            encode(data),
            data["target"],
        )

        return path, publication

    def test_workspace_permissions(self):

        for directory in (
            self.root,
            self.manager.workspace,
            self.manager.state,
        ):

            self.assertEqual(
                directory.stat().st_mode & 0o777,
                0o700,
            )

    def test_runtime_disabled(self):

        with self.assertRaisesRegex(
            storage.FirmwareStorageError,
            "^FIRMWARE_RUNTIME_DISABLED$",
        ):

            storage.FirmwareWorkspace(
                storage.PRODUCTION_ROOT,
                storage.PRODUCTION_UPDATE,
            )

    def test_laboratory_production_rejected(self):

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            storage.FirmwareWorkspace(
                storage.PRODUCTION_ROOT,
                storage.PRODUCTION_UPDATE,
                laboratory=True,
            )

    def test_laboratory_same_directory_rejected(self):

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            storage.FirmwareWorkspace(
                self.root,
                self.root,
                laboratory=True,
            )

    def test_unsafe_private_directory(self):

        self.manager.workspace.chmod(0o755)

        with self.assertRaisesRegex(
            storage.FirmwareStorageError,
            "^UNSAFE_PRIVATE_DIRECTORY_MODE$",
        ):

            self.manager.initialize()

    def test_symlink_directory_rejected(self):

        self.manager.workspace.rmdir()

        self.manager.workspace.symlink_to(
            self.update,
            target_is_directory=True,
        )

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            self.manager.initialize()

    def test_lock_exclusive(self):

        other = storage.FirmwareWorkspace(
            self.root,
            self.update,
            laboratory=True,
        )

        with self.manager.locked():

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^FIRMWARE_LOCK_BUSY$",
            ):

                with other.locked():
                    self.fail("Concurrent lock")

        with other.locked():
            self.assertIsNotNone(other._lock_fd)

    def test_lock_reentrant_rejected(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^FIRMWARE_ALREADY_LOCKED$",
            ):

                with self.manager.locked():
                    self.fail("Reentrant lock")

    def test_lock_required(self):

        with self.assertRaisesRegex(
            storage.FirmwareStorageError,
            "^FIRMWARE_LOCK_REQUIRED$",
        ):

            self.manager.new_candidate()

    def test_lock_released_after_exception(self):

        with self.assertRaises(ValueError):

            with self.manager.locked():

                raise ValueError("test")

        with self.manager.locked():
            self.assertIsNotNone(
                self.manager._lock_fd
            )

    def test_symlink_lock_rejected(self):

        other = self.base / "other.lock"
        other.write_bytes(b"untouched")

        self.manager.lock_path.symlink_to(other)

        with self.assertRaises(OSError):

            with self.manager.locked():
                self.fail("Symlink lock accepted")

        self.assertEqual(
            other.read_bytes(),
            b"untouched",
        )

    def test_unique_candidate_directories(self):

        with self.manager.locked():

            first = self.manager.new_candidate()
            second = self.manager.new_candidate()

        self.assertNotEqual(first, second)

    def test_storage_requirement_ng(self):

        expected = (
            256624640
            + 256360296
            + 128 * storage.MIB
        )

        self.assertEqual(
            storage.storage_requirement(
                256624640,
                256360296,
            ),
            expected,
        )

    def test_storage_requirement_ne(self):

        expected = (
            272035840
            + 271928925
            + 128 * storage.MIB
        )

        self.assertEqual(
            storage.storage_requirement(
                272035840,
                271928925,
            ),
            expected,
        )

    def test_downloaded_package_not_counted_twice(self):

        self.assertEqual(
            storage.storage_requirement(
                256624640,
                256360296,
                downloaded=True,
            ),
            256360296 + 128 * storage.MIB,
        )

    def test_storage_boundary(self):

        required = storage.storage_requirement(
            10000,
            8000,
        )

        self.assertFalse(
            storage.check_storage_space(
                required - 1,
                10000,
                8000,
            ).allowed
        )

        self.assertTrue(
            storage.check_storage_space(
                required,
                10000,
                8000,
            ).allowed
        )

    def test_invalid_space_values(self):

        for value in (
            None, True, -1, 1.5, "1000"
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    storage.FirmwareStorageError
                ):

                    storage.check_storage_space(
                        value,
                        10000,
                        8000,
                    )

    def test_invalid_storage_requirements(self):

        for size, extracted in (
            (0, 0),
            (100, 100),
            (100, 101),
            (True, 1),
            (-1, 1),
        ):

            with self.assertRaises(
                storage.FirmwareStorageError
            ):

                storage.storage_requirement(
                    size,
                    extracted,
                )

    def test_flash_same_size(self):

        decision = storage.check_flash_space(
            32 * storage.MIB,
            100,
            200,
            100,
            200,
        )

        self.assertTrue(decision.allowed)

        self.assertEqual(
            decision.required_bytes,
            32 * storage.MIB,
        )

    def test_flash_final_growth(self):

        decision = storage.check_flash_space(
            32 * storage.MIB + 100,
            100,
            200,
            120,
            280,
        )

        self.assertTrue(decision.allowed)

        self.assertEqual(
            decision.required_bytes,
            32 * storage.MIB + 100,
        )

    def test_flash_intermediate_kernel_growth(self):

        decision = storage.check_flash_space(
            32 * storage.MIB + 49,
            100,
            200,
            150,
            100,
        )

        self.assertFalse(decision.allowed)

        self.assertEqual(
            decision.required_bytes,
            32 * storage.MIB + 50,
        )

    def test_flash_smaller_firmware(self):

        decision = storage.check_flash_space(
            32 * storage.MIB,
            100,
            200,
            50,
            100,
        )

        self.assertTrue(decision.allowed)

    def test_flash_invalid_sizes(self):

        with self.assertRaises(
            storage.FirmwareStorageError
        ):

            storage.check_flash_space(
                1000, 0, 200, 100, 200
            )

    def test_handoff_requires_authorization(self):

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^FIRMWARE_HANDOFF_NOT_AUTHORIZED$",
            ):

                self.manager.handoff(
                    path, publication
                )

            self.assertTrue(path.exists())

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )

    def test_handoff_success(self):

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            inode = path.stat().st_ino
            data = path.read_bytes()

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                destination = self.manager.handoff(
                    path,
                    publication,
                    authorized=True,
                )

            self.assertFalse(path.exists())

            self.assertEqual(
                destination.stat().st_ino,
                inode,
            )

            self.assertEqual(
                destination.stat().st_nlink,
                1,
            )

            self.assertEqual(
                destination.read_bytes(),
                data,
            )

    def test_existing_update_preserved(self):

        existing = self.update / "other.tar"
        existing.write_bytes(b"preserve")

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^NATIVE_UPDATE_DIRECTORY_NOT_EMPTY$",
            ):

                self.manager.handoff(
                    path,
                    publication,
                    authorized=True,
                )

            self.assertTrue(path.exists())

        self.assertEqual(
            existing.read_bytes(),
            b"preserve",
        )

    def test_bypass_marker_preserved_and_blocked(self):

        marker = self.update / ".nocheck"
        marker.touch()

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^NATIVE_UPDATE_DIRECTORY_NOT_EMPTY$",
            ):

                self.manager.handoff(
                    path,
                    publication,
                    authorized=True,
                )

        self.assertTrue(marker.exists())

    def test_insufficient_storage_blocks_handoff(self):

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            with patch.object(
                storage,
                "available_bytes",
                return_value=0,
            ):

                with self.assertRaisesRegex(
                    storage.FirmwareStorageError,
                    "^INSUFFICIENT_STORAGE_SPACE$",
                ):

                    self.manager.handoff(
                        path,
                        publication,
                        authorized=True,
                    )

            self.assertTrue(path.exists())

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )

    def test_corrupted_candidate_blocks_handoff(self):

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            with path.open("r+b") as stream:

                stream.seek(0)
                stream.write(b"BAD")

            with self.assertRaisesRegex(
                ValueError,
                "^PACKAGE_SHA256_MISMATCH$",
            ):

                self.manager.handoff(
                    path,
                    publication,
                    authorized=True,
                )

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )

    def test_candidate_permissions_required(self):

        with self.manager.locked():

            path, publication = (
                self.build_candidate()
            )

            path.chmod(0o644)

            with self.assertRaisesRegex(
                storage.FirmwareStorageError,
                "^UNSAFE_CANDIDATE_FILE$",
            ):

                self.manager.handoff(
                    path,
                    publication,
                    authorized=True,
                )


if __name__ == "__main__":
    unittest.main()
