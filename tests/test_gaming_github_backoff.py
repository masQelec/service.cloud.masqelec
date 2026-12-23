import tempfile
import unittest

from pathlib import Path

from lib.gaming_github_backoff import (
    PublicationBackoff,
    retry_seconds,
)


class BackoffTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.directory = Path(self.temp.name) / "backoff"
        self.now = 1800000000

    def instance(self):
        return PublicationBackoff(
            self.directory,
            clock=lambda: self.now,
        )

    def test_initially_available(self):
        self.instance().check()

    def test_http_502(self):
        self.instance().observe(502)

        with self.assertRaises(OSError):
            self.instance().check()

        self.now += 30
        self.instance().check()

    def test_retry_after(self):
        self.instance().observe(429, "600")

        self.now += 599

        with self.assertRaises(OSError):
            self.instance().check()

        self.now += 1
        self.instance().check()

    def test_primary_rate_limit(self):
        self.instance().observe(
            403, "", "0", str(self.now + 3600)
        )

        self.assertEqual(
            self.instance().deadline(),
            self.now + 3600,
        )

    def test_secondary_rate_limit(self):
        self.instance().observe(403)

        self.assertEqual(
            self.instance().deadline(),
            self.now + 60,
        )

    def test_restart_preserves_deadline(self):
        self.instance().observe(503, "120")

        with self.assertRaises(OSError):
            self.instance().check()

        self.now += 120
        self.instance().check()

    def test_does_not_shorten_existing_pause(self):
        self.instance().observe(429, "900")
        self.instance().observe(502, "30")

        self.assertEqual(
            self.instance().deadline(),
            self.now + 900,
        )

    def test_http_404_does_not_pause(self):
        self.instance().observe(404)
        self.instance().check()

    def test_http_409_does_not_pause(self):
        self.instance().observe(409)
        self.instance().check()

    def test_http_date(self):
        self.assertEqual(
            retry_seconds(
                "Thu, 01 Jan 1970 00:02:00 GMT", 60
            ),
            60,
        )

    def test_invalid_retry_after(self):
        self.assertEqual(
            retry_seconds("invalid", self.now), 0
        )

    def test_corrupted_deadline(self):
        instance = self.instance()
        instance.observe(502)
        instance.path.write_bytes(b"{}")

        with self.assertRaises(ValueError):
            instance.check()


if __name__ == "__main__":
    unittest.main()
