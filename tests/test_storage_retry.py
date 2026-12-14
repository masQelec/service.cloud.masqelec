from datetime import datetime, timezone
from io import BytesIO
import socket
import unittest
from urllib.error import HTTPError, URLError

from lib import storage_fetch, storage_observation, storage_retry


class RetryTest(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.worker = storage_retry.Retry(clock=lambda: self.now, jitter=lambda a, b: 1)
        self.calls = 0

    def fail(self):
        self.calls += 1
        self.assertEqual(self.worker.tick(True, self.fail), "IN_PROGRESS")
        return storage_retry.Result("HTTPS_UNAVAILABLE")

    def test_offline_start_retry_and_link_recovery(self):
        self.assertEqual(self.worker.tick(False, self.fail), "NO_ROUTE")
        self.assertEqual(self.calls, 0)
        self.assertEqual(self.worker.tick(True, self.fail), "HTTPS_UNAVAILABLE")
        self.assertTrue(self.worker.pending)
        self.assertEqual(self.worker.tick(True, self.fail), "WAIT_RETRY")
        self.assertEqual(self.worker.tick(False, self.fail), "NO_ROUTE")
        self.assertEqual(self.worker.tick(True, self.fail), "HTTPS_UNAVAILABLE")
        self.assertEqual(self.calls, 2)
        self.now += 20
        self.assertEqual(self.worker.tick(True, lambda: storage_retry.Result("COMPLETE")), "COMPLETE")
        self.assertFalse(self.worker.pending)

    def test_retry_after_survives_link_change(self):
        self.worker.tick(True, lambda: storage_retry.Result("HTTP_429", 47))
        self.now += 10
        self.worker.tick(False, self.fail)
        self.assertEqual(self.worker.tick(True, self.fail), "WAIT_RETRY")
        self.now += 37
        self.assertEqual(self.worker.tick(True, self.fail), "HTTPS_UNAVAILABLE")

    def test_transport_distinguishes_dns_https_and_rate_limit(self):
        def fetch(error):
            def fail(*args, **kwargs):
                raise error
            return storage_fetch.fetch("https://example.invalid", fail)
        self.assertEqual(fetch(URLError(socket.gaierror()))["code"], "DNS_UNAVAILABLE")
        self.assertEqual(fetch(URLError(TimeoutError()))["code"], "HTTPS_UNAVAILABLE")
        with HTTPError("https://example.invalid", 429, "", {"Retry-After": "123"}, BytesIO()) as error:
            response = fetch(error)
        self.assertEqual(response, {"code": "HTTP_429", "retry_after": 123})
        self.assertEqual(storage_fetch.retry_after("Wed, 01 Jan 2025 00:01:00 GMT",
                         datetime(2025, 1, 1, tzinfo=timezone.utc)), 60)

    def test_oauth_status_does_not_infer_auth_failure_from_transport(self):
        self.assertEqual(storage_observation.oauth("OAUTH_AUTH_FAILURE")["oauth"], "AUTH_FAILURE")
        self.assertEqual(storage_observation.oauth("OAUTH_UNAVAILABLE")["oauth"], "UNKNOWN")
        self.assertEqual(storage_observation.oauth("OAUTH_RATE_LIMITED")["onedrive_https"], "RATE_LIMITED")
        mountinfo = "31 27 8:1 / /storage rw - ext4 /dev/mmcblk0 rw"
        self.assertEqual(storage_observation.presence(mountinfo), "ABSENT")
        partial = "32 31 0:27 / /storage/.mnt/videos/1 rw - fuse.rclone example rw"
        self.assertEqual(storage_observation.presence(partial), "PARTIAL")
