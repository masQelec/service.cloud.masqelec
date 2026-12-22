import errno
import unittest

from unittest.mock import patch

from lib import gaming_navigation as nav

import test_gaming_navigation as fixtures


class ActivationRecoveryTests(unittest.TestCase):

    setUp = fixtures.NavigationTests.setUp
    local_images = staticmethod(
        fixtures.NavigationTests.local_images
    )
    inventory = staticmethod(
        fixtures.NavigationTests.inventory
    )

    def prepare(self):
        first = self.inventory(["roms/gba/A.gba"])

        self.master.publish(self.remote, first)
        self.client.sync(self.remote)

        previous = self.client.read()

        second = self.inventory([
            "roms/gba/A.gba",
            "roms/snes/B.sfc",
        ])

        self.master.publish(self.remote, second)

        return previous

    def test_candidate_write_failure_preserves_active(self):
        previous = self.prepare()

        original = nav._replace_private

        def fail(path, data):
            if str(path).endswith("view-pending.json"):
                raise OSError(errno.ENOSPC, "Disk full")
            return original(path, data)

        with patch.object(nav, "_replace_private", fail):
            with self.assertRaises(OSError):
                self.client.sync(self.remote)

        self.assertEqual(self.client.read(), previous)

        self.assertEqual(
            self.client.sync(self.remote),
            "ACTIVATED",
        )

    def test_floor_write_failure_preserves_active(self):
        previous = self.prepare()

        original = nav._replace_private

        def fail(path, data):
            if str(path).endswith("revision-floor.json"):
                raise OSError(errno.ENOSPC, "Disk full")
            return original(path, data)

        with patch.object(nav, "_replace_private", fail):
            with self.assertRaises(OSError):
                self.client.sync(self.remote)

        self.assertEqual(self.client.read(), previous)

        self.assertEqual(
            self.client.sync(self.remote),
            "ACTIVATED",
        )

    def test_interrupted_commit_recovers(self):
        self.prepare()

        original = nav.os.replace

        def fail(source, destination, *args, **kwargs):
            if str(source).endswith("view-pending.json"):
                raise OSError(errno.ENOSPC, "Disk full")

            return original(
                source, destination, *args, **kwargs
            )

        with patch.object(nav.os, "replace", fail):
            with self.assertRaises(OSError):
                self.client.sync(self.remote)

        recovered = self.client.read()

        self.assertEqual(
            recovered["manifest"]["revision"], 2
        )

        self.assertEqual(
            len(recovered["index"]["games"]), 2
        )

        self.assertFalse(
            (
                self.client.directory
                / "view-pending.json"
            ).exists()
        )

    def test_unchanged_does_not_rewrite_floor(self):
        self.prepare()

        self.client.sync(self.remote)

        floor = (
            self.client.directory
            / "revision-floor.json"
        )

        before = floor.stat()

        self.assertEqual(
            self.client.sync(self.remote),
            "UNCHANGED",
        )

        after = floor.stat()

        self.assertEqual(
            (before.st_ino, before.st_mtime_ns),
            (after.st_ino, after.st_mtime_ns),
        )


if __name__ == "__main__":
    unittest.main()
