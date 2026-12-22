import os
import tempfile
import unittest

from pathlib import Path

from lib import backend_revision as revision


class BackendRevisionTests(unittest.TestCase):

    def setUp(self):
        previous_umask = os.umask(0o077)
        self.addCleanup(os.umask, previous_umask)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        (self.root / "lib").mkdir()

        (self.root / "addon.xml").write_text(
            '<addon version="2.3.43"/>'
        )

        self.source = self.root / "lib/cloud_daemon.py"
        self.source.write_text("VALUE = 1\n")

        self.detector = revision.Revision(self.root)

    def test_unchanged(self):
        self.assertFalse(self.detector.changed())
        self.assertFalse(self.detector.changed())

    def test_same_version_new_code(self):
        self.source.write_text("VALUE = 2\n")

        self.assertFalse(self.detector.changed())
        self.assertTrue(self.detector.changed())

    def test_incomplete_installation(self):
        self.source.unlink()

        self.assertFalse(self.detector.changed())
        self.assertFalse(self.detector.changed())

    def test_changing_candidate(self):
        self.source.write_text("VALUE = 2\n")
        self.assertFalse(self.detector.changed())

        self.source.write_text("VALUE = 3\n")
        self.assertFalse(self.detector.changed())

        self.assertTrue(self.detector.changed())

    def test_original_code_restored(self):
        self.source.write_text("VALUE = 2\n")
        self.assertFalse(self.detector.changed())

        self.source.write_text("VALUE = 1\n")
        self.assertFalse(self.detector.changed())
        self.assertFalse(self.detector.changed())

    def test_new_module_detected(self):
        (self.root / "lib/new.py").write_text("VALUE = 3\n")

        self.assertFalse(self.detector.changed())
        self.assertTrue(self.detector.changed())

    def test_symlink_rejected(self):
        target = self.root / "external.py"
        target.write_text("VALUE = 3\n")

        self.source.unlink()
        self.source.symlink_to(target)

        self.assertFalse(self.detector.changed())
        self.assertFalse(self.detector.changed())


if __name__ == "__main__":
    unittest.main()
