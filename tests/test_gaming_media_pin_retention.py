import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import gaming_media_pins as media


class PinRetentionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.pins = media.Pins(Path(self.temp.name))
        self.boot = media.BOOT.read_text().strip()

        self.owner = {
            "session": "test-session",
            "generation": "a" * 64,
            "boot_id": self.boot,
            "pid": os.getpid(),
            "starttime": media.process_start(os.getpid()),
        }

        result = self.pins.acquire(
            **self.owner,
            verify=lambda generation: "OK",
        )

        self.assertEqual(result["result"], "OK")
        self.pin_id = result["pin_id"]

    def test_dead_supervisor_retained(self):
        with patch.object(
            media,
            "process_start",
            side_effect=ProcessLookupError,
        ):
            self.assertEqual(self.pins.reconcile(), 0)

        self.assertIn("test-session", self.pins.load())

    def test_reused_pid_retained(self):
        with patch.object(
            media,
            "process_start",
            return_value=self.owner["starttime"] + 1,
        ):
            self.assertEqual(self.pins.reconcile(), 0)

        self.assertIn("test-session", self.pins.load())

    def test_previous_boot_retired(self):
        state = self.pins.load()
        state["test-session"]["boot_id"] = "previous-boot"

        self.pins.save(state)

        self.assertEqual(self.pins.reconcile(), 1)
        self.assertEqual(self.pins.load(), {})

    def test_explicit_release_preserved(self):
        owner = dict(self.owner)
        del owner["generation"]

        result = self.pins.release(
            **owner,
            pin_id=self.pin_id,
        )

        self.assertEqual(result["result"], "RELEASED")
        self.assertEqual(self.pins.load(), {})


if __name__ == "__main__":
    unittest.main()
