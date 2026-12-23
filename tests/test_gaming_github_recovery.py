import base64
import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from lib.gaming_github import GamingGitHub
from lib.gaming_github_batch import (
    GroupedMedia,
    git_blob_sha,
)
from lib.gaming_github_recovery import BlobRecovery


class RecoveryTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.directory = Path(self.temp.name) / "journal"
        self.remote = {}
        self.posts = 0
        self.gets = 0
        self.failure = None

        self.raw = b"immutable test object"
        self.sha = git_blob_sha(self.raw)
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def publisher(self):
        transport = GamingGitHub(
            branch="lab/gaming-catalog-v2",
            request=self.request,
            publish_authorized=True,
        )

        transport.blob_recovery = BlobRecovery(
            self.directory
        )

        publisher = GroupedMedia(
            transport,
            log=lambda _: None,
        )

        publisher.call = Mock(
            side_effect=self.call
        )

        return publisher

    def request(self, method, url, headers, body, limit):
        self.assertEqual(method, "GET")
        self.assertEqual(
            headers["Accept"],
            "application/vnd.github.raw+json",
        )

        self.gets += 1

        sha = url.rsplit("/", 1)[-1]

        if sha not in self.remote:
            return 404, b""

        return 200, self.remote[sha]

    def call(self, method, path, expected, payload=None):
        self.assertEqual(method, "POST")
        self.assertEqual(path, "blobs")

        self.posts += 1

        raw = base64.b64decode(
            payload["content"], validate=True
        )

        sha = git_blob_sha(raw)

        if self.failure == "before":
            raise OSError("HTTP 502")

        self.remote[sha] = raw

        if self.failure == "after":
            raise OSError("HTTP 502")

        return {"sha": sha}

    def receipt(self):
        return self.directory / (self.digest + ".json")

    def test_legacy_blob_reused_without_post(self):
        self.remote[self.sha] = self.raw

        publisher = self.publisher()
        publisher.recovery.probe_existing = True

        self.assertEqual(
            publisher.ensure_blob(self.raw),
            self.sha,
        )

        self.assertEqual(self.posts, 0)
        self.assertEqual(self.gets, 1)
        self.assertTrue(self.receipt().exists())

    def test_legacy_missing_blob_uploaded(self):
        publisher = self.publisher()
        publisher.recovery.probe_existing = True

        self.assertEqual(
            publisher.ensure_blob(self.raw),
            self.sha,
        )

        self.assertEqual(self.posts, 1)
        self.assertEqual(self.gets, 1)
        self.assertTrue(self.receipt().exists())

    def test_legacy_corrupted_blob_rejected(self):
        self.remote[self.sha] = b"corrupted"

        publisher = self.publisher()
        publisher.recovery.probe_existing = True

        with self.assertRaises(ValueError):
            publisher.ensure_blob(self.raw)

        self.assertEqual(self.posts, 0)
        self.assertEqual(self.gets, 1)

    def test_legacy_probe_failure_preserves_receipt(self):
        publisher = self.publisher()
        publisher.recovery.probe_existing = True

        publisher.transport.request = Mock(
            return_value=(502, b"")
        )

        with self.assertRaises(OSError):
            publisher.ensure_blob(self.raw)

        self.assertEqual(self.posts, 0)
        self.assertTrue(self.receipt().exists())

    def test_successful_upload(self):
        publisher = self.publisher()

        self.assertEqual(
            publisher.ensure_blob(self.raw),
            self.sha,
        )

        self.assertTrue(self.receipt().exists())
        self.assertEqual(self.posts, 1)

    def test_restart_after_confirmed_upload(self):
        self.publisher().ensure_blob(self.raw)

        self.assertEqual(
            self.publisher().ensure_blob(self.raw),
            self.sha,
        )

        self.assertEqual(self.posts, 1)
        self.assertEqual(self.gets, 1)

    def test_http_failure_after_remote_write(self):
        self.failure = "after"

        with self.assertRaises(OSError):
            self.publisher().ensure_blob(self.raw)

        self.assertTrue(self.receipt().exists())

        self.failure = None

        self.assertEqual(
            self.publisher().ensure_blob(self.raw),
            self.sha,
        )

        self.assertEqual(self.posts, 1)
        self.assertEqual(self.gets, 1)

    def test_http_failure_before_remote_write(self):
        self.failure = "before"

        with self.assertRaises(OSError):
            self.publisher().ensure_blob(self.raw)

        self.failure = None

        self.assertEqual(
            self.publisher().ensure_blob(self.raw),
            self.sha,
        )

        self.assertEqual(self.posts, 2)
        self.assertEqual(self.gets, 1)

    def test_remote_blob_removed(self):
        self.publisher().ensure_blob(self.raw)
        self.remote.clear()

        self.publisher().ensure_blob(self.raw)

        self.assertEqual(self.posts, 2)
        self.assertEqual(self.gets, 1)

    def test_corrupted_remote_blob(self):
        self.publisher().ensure_blob(self.raw)
        self.remote[self.sha] = b"corrupted"

        with self.assertRaises(ValueError):
            self.publisher().ensure_blob(self.raw)

        self.assertEqual(self.posts, 1)

    def test_corrupted_receipt(self):
        self.publisher().ensure_blob(self.raw)
        self.receipt().write_bytes(b"{}")

        with self.assertRaises(ValueError):
            self.publisher().ensure_blob(self.raw)

        self.assertEqual(self.posts, 1)

    def test_symlink_receipt_rejected(self):
        self.publisher().ensure_blob(self.raw)

        receipt = self.receipt()
        target = Path(self.temp.name) / "other"

        receipt.rename(target)
        receipt.symlink_to(target)

        with self.assertRaises(OSError):
            self.publisher().ensure_blob(self.raw)

        self.assertEqual(self.posts, 1)

    def test_revoked_authorization(self):
        publisher = self.publisher()

        publisher.guard = Mock(
            side_effect=PermissionError("Revoked")
        )

        with self.assertRaises(PermissionError):
            publisher.ensure_blob(self.raw)

        self.assertEqual(self.posts, 0)
        self.assertFalse(self.directory.exists())

    def test_receipt_retirement(self):
        publisher = self.publisher()
        publisher.ensure_blob(self.raw)

        publisher.remember_receipt(
            self.raw, self.sha
        )

        publisher.retire_receipts()

        self.assertFalse(self.receipt().exists())

    def test_wrong_sha_retirement_rejected(self):
        publisher = self.publisher()
        publisher.ensure_blob(self.raw)

        with self.assertRaises(ValueError):
            publisher.recovery.retire(
                self.digest, "0" * 40
            )

        self.assertTrue(self.receipt().exists())

    def test_repeated_retirement(self):
        publisher = self.publisher()
        publisher.ensure_blob(self.raw)

        publisher.recovery.retire(
            self.digest, self.sha
        )

        publisher.recovery.retire(
            self.digest, self.sha
        )

        self.assertFalse(self.receipt().exists())


if __name__ == "__main__":
    unittest.main()
