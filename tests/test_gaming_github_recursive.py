import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock

from lib import gaming_catalog as c
from lib.gaming_github import GamingGitHub
from lib.gaming_github_batch import (
    GroupedMedia,
    RESPONSE_LIMIT,
)
from lib.gaming_github_recovery import BlobRecovery


ROOT = "a" * 40
MEDIA = "b" * 40
PREFIX = "c" * 40
BLOB = "d" * 40
DIGEST = "ab" + "0" * 62


class RecursiveTreeTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.transport = GamingGitHub(
            branch="lab/gaming-catalog-v2",
            publish_authorized=True,
            request=Mock(),
        )

        self.transport.blob_recovery = BlobRecovery(
            Path(temp.name) / "journal"
        )

        self.publisher = GroupedMedia(
            self.transport,
            log=lambda _: None,
        )

        self.publisher.media_root_sha = Mock(
            return_value=MEDIA
        )

        self.directory = {
            "ab": {
                "path": "ab",
                "type": "tree",
                "mode": "040000",
                "sha": PREFIX,
            }
        }

        self.entry = {
            "path": "ab/" + DIGEST,
            "type": "blob",
            "mode": "100644",
            "sha": BLOB,
        }

        self.publisher.tree = Mock(
            return_value=self.directory
        )

    def response(self, entries, *, truncated=False, sha=MEDIA):
        self.transport.request.return_value = (
            200,
            c.encode({
                "sha": sha,
                "truncated": truncated,
                "tree": entries,
            }),
        )

    def test_complete_recursive_snapshot(self):
        self.response([
            self.directory["ab"],
            self.entry,
        ])

        directories, snapshot = (
            self.publisher.media_snapshot(ROOT)
        )

        self.assertEqual(directories, self.directory)
        self.assertEqual(
            snapshot["ab"][DIGEST]["sha"],
            BLOB,
        )

        self.transport.request.assert_called_once()
        self.publisher.tree.assert_not_called()

    def test_truncated_snapshot_fallback(self):
        self.response([], truncated=True)

        directories, snapshot = (
            self.publisher.media_snapshot(ROOT)
        )

        self.assertEqual(directories, self.directory)
        self.assertIsNone(snapshot)
        self.publisher.tree.assert_called_once_with(MEDIA)

    def test_oversized_snapshot_fallback(self):
        self.transport.request.return_value = (
            200,
            b"x" * (RESPONSE_LIMIT + 1),
        )

        directories, snapshot = (
            self.publisher.media_snapshot(ROOT)
        )

        self.assertEqual(directories, self.directory)
        self.assertIsNone(snapshot)

    def test_wrong_tree_sha_rejected(self):
        self.response([], sha="f" * 40)

        with self.assertRaises(ValueError):
            self.publisher.media_snapshot(ROOT)

    def test_duplicate_path_rejected(self):
        self.response([
            self.directory["ab"],
            self.entry,
            self.entry,
        ])

        with self.assertRaises(ValueError):
            self.publisher.media_snapshot(ROOT)

    def test_missing_prefix_rejected(self):
        self.response([self.entry])

        with self.assertRaises(ValueError):
            self.publisher.media_snapshot(ROOT)

    def test_invalid_prefix_type_rejected(self):
        self.response([
            {
                **self.directory["ab"],
                "type": "blob",
            }
        ])

        with self.assertRaises(ValueError):
            self.publisher.media_snapshot(ROOT)

    def test_http_failure_rejected(self):
        self.transport.request.return_value = (
            502, b""
        )

        with self.assertRaises(OSError):
            self.publisher.media_snapshot(ROOT)

    def test_absent_media_root(self):
        self.publisher.media_root_sha.return_value = None

        self.assertEqual(
            self.publisher.media_snapshot(ROOT),
            ({}, {}),
        )

        self.transport.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
