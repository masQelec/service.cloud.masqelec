# -*- coding: utf-8 -*-

import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_candidates as candidates
from lib import firmware_policy as policy
from lib import firmware_storage as storage


class FirmwareLifecycleTests(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        base = Path(temporary.name)

        self.manager = storage.FirmwareWorkspace(
            base / "firmware",
            base / "update",
            laboratory=True,
        )

        (base / "update").mkdir(mode=0o700)

        self.manager.initialize()

        self.registry = candidates.CandidateRegistry(
            self.manager
        )

    def create_ready(self, kind, filename):

        directory = self.registry.create(
            kind, filename
        )

        path = directory / filename

        path.write_bytes(b"test")

        path.chmod(0o600)

        self.registry.mark_ready(
            directory.name
        )

        return directory, path

    def test_consumed_package_directory_removed(self):

        with self.manager.locked():

            directory, path = self.create_ready(
                "package",
                "CoreELEC-test.tar",
            )

            path.unlink()

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (directory.name,),
            )

            self.assertFalse(directory.exists())

    def test_ready_package_preserved(self):

        with self.manager.locked():

            directory, path = self.create_ready(
                "package",
                "CoreELEC-test.tar",
            )

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (),
            )

            self.assertTrue(path.exists())

    def test_ready_metadata_removed(self):

        with self.manager.locked():

            directory, path = self.create_ready(
                "manifest",
                policy.MANIFEST_NAME,
            )

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (directory.name,),
            )

            self.assertFalse(directory.exists())

    def test_current_transfer_preserved(self):

        with self.manager.locked():

            directory = self.registry.create(
                "manifest",
                policy.MANIFEST_NAME,
            )

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (),
            )

            self.assertTrue(directory.exists())

    def test_unregistered_directory_preserved(self):

        with self.manager.locked():

            directory = self.manager.new_candidate()

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (),
            )

            self.assertTrue(directory.exists())

    def test_capacity_includes_unknown_candidates(self):

        with self.manager.locked():

            for _ in range(
                policy.MAX_REGISTERED_CANDIDATES
            ):

                self.manager.new_candidate()

            with self.assertRaisesRegex(
                candidates.FirmwareCandidateError,
                "CANDIDATE_CAPACITY_EXHAUSTED",
            ):

                self.registry.create(
                    "manifest",
                    policy.MANIFEST_NAME,
                )

            self.assertEqual(
                len(self.registry.inventory()),
                policy.MAX_REGISTERED_CANDIDATES,
            )

    def test_invalid_filename_no_directory_created(self):

        with self.manager.locked():

            before = self.registry.inventory()

            with self.assertRaises(
                candidates.FirmwareCandidateError
            ):

                self.registry.create(
                    "manifest",
                    "../unexpected",
                )

            self.assertEqual(
                self.registry.inventory(),
                before,
            )

    def test_unknown_candidate_file_preserved(self):

        with self.manager.locked():

            directory, path = self.create_ready(
                "manifest",
                policy.MANIFEST_NAME,
            )

            unknown = directory / "unknown"

            unknown.write_bytes(b"preserve")

            unknown.chmod(0o600)

            self.assertEqual(
                self.registry.cleanup_inactive(),
                (),
            )

            self.assertTrue(path.exists())
            self.assertTrue(unknown.exists())


if __name__ == "__main__":
    unittest.main()
