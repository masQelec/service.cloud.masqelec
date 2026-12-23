"""Offline regression of grouped immutable Gaming media publication."""

import unittest
from unittest.mock import Mock
from pathlib import Path
import tempfile

from lib.gaming_github_recovery import BlobRecovery

from lib import gaming_catalog as c
from lib.gaming_github import GamingGitHub
from lib.gaming_github_batch import GroupedMedia, git_blob_sha


HEAD = "a" * 40
ROOT = "b" * 40
TREE = "c" * 40
COMMIT = "d" * 40
PREFIX_TREE = "e" * 40


class FakeGroupedMedia(GroupedMedia):
    def __init__(self, *, existing=None, conflict=False,
                 change_head=False, guard=lambda: None):

        transport = GamingGitHub(
            branch="lab/gaming-catalog-v2",
            request=Mock(),
            publish_authorized=True,
        )

        self.temporary = tempfile.TemporaryDirectory()
        transport.blob_recovery = BlobRecovery(
            Path(self.temporary.name) / "journal"
        )

        super().__init__(
            transport, guard, log=lambda _: None
        )

        self.existing = existing or {}
        self.conflict = conflict
        self.change_head = change_head
        self.head_calls = 0
        self.calls = []
        self.generated = {}

    def head(self):
        self.guard()
        self.head_calls += 1

        if self.change_head and self.head_calls > 1:
            return "f" * 40

        return HEAD

    def commit_tree(self, commit):
        self.guard()
        assert commit == HEAD
        return ROOT

    def media_snapshot(self, root):
        directories = self.media_directory(root)

        values = (
            self.generated if root == TREE
            else self.existing
        )

        snapshot = {
            prefix: {
                key: value
                for key, value in values.items()
                if key.startswith(prefix)
            }
            for prefix in directories
        }

        return directories, snapshot

    def media_directory(self, root):
        self.guard()

        if root == ROOT:
            prefixes = {key[:2] for key in self.existing}
        elif root == TREE:
            prefixes = {key[:2] for key in self.generated}
        else:
            raise AssertionError(root)

        return {
            prefix: {
                "type": "tree",
                "sha": prefix + "0" * 38,
            }
            for prefix in prefixes
        }

    def tree(self, sha):
        self.guard()
        prefix = sha[:2]

        values = (
            self.generated
            if self.generated
            else self.existing
        )

        return {
            key: value
            for key, value in values.items()
            if key.startswith(prefix)
        }

    def call(self, method, path, expected, payload=None):
        self.guard()
        self.calls.append((method, path, payload))

        if method == "POST" and path == "blobs":
            import base64

            raw = base64.b64decode(payload["content"])
            return {
                "sha": "0" * 40 if self.conflict else git_blob_sha(raw)
            }

        if method == "POST" and path == "trees":
            assert payload["base_tree"] == ROOT
            self.generated = dict(self.existing)

            for item in payload["tree"]:
                key = item["path"].rsplit("/", 1)[-1]
                self.generated[key] = dict(item)

            return {"sha": TREE, "truncated": False}

        if method == "POST" and path == "commits":
            assert payload["parents"] == [HEAD]
            assert payload["tree"] == TREE

            return {
                "sha": COMMIT,
                "tree": {"sha": TREE},
                "parents": [{"sha": HEAD}],
            }

        if method == "PATCH":
            assert payload == {"sha": COMMIT, "force": False}

            return {"object": {"sha": COMMIT}}

        raise AssertionError((method, path))


def images(count):
    descriptors = {}
    payloads = {}

    for index in range(count):
        raw = b"\x89PNG\r\n\x1a\n" + str(index).encode()
        digest = c.digest(raw)

        descriptors[digest] = {
            "sha256": digest,
            "bytes": len(raw),
            "type": "image/png",
        }

        payloads[digest] = raw

    return descriptors, payloads


class GroupedMediaTests(unittest.TestCase):

    def publisher(self, **kwargs):
        publisher = FakeGroupedMedia(**kwargs)
        self.addCleanup(publisher.temporary.cleanup)
        return publisher


    def test_git_blob_sha(self):
        self.assertEqual(
            git_blob_sha(b"hello\n"),
            "ce013625030ba8dba906f756967f9e9ca394464a",
        )

    def test_500_images_one_commit(self):
        descriptors, payloads = images(500)
        publisher = self.publisher()

        result = publisher.publish(
            descriptors,
            lambda image: payloads[image["sha256"]],
        )

        self.assertEqual(result, {
            "existing": 0,
            "uploaded": 500,
            "commits": 1,
        })

        operations = [path for _, path, _ in publisher.calls]

        self.assertEqual(operations.count("blobs"), 500)
        self.assertEqual(operations.count("trees"), 1)
        self.assertEqual(operations.count("commits"), 1)
        self.assertEqual(
            sum(method == "PATCH" for method, _, _ in publisher.calls),
            1,
        )

    def test_existing_images_zero_writes(self):
        descriptors, payloads = images(20)

        existing = {
            key: {
                "type": "blob",
                "mode": "100644",
                "sha": git_blob_sha(raw),
            }
            for key, raw in payloads.items()
        }

        publisher = self.publisher(existing=existing)

        result = publisher.publish(
            descriptors,
            lambda image: payloads[image["sha256"]],
        )

        self.assertEqual(result, {
            "existing": 20,
            "uploaded": 0,
            "commits": 0,
        })

        self.assertEqual(publisher.calls, [])

    def test_resume_partial_publication(self):
        descriptors, payloads = images(30)

        existing = {
            key: {
                "type": "blob",
                "mode": "100644",
                "sha": git_blob_sha(payloads[key]),
            }
            for key in list(payloads)[:10]
        }

        publisher = self.publisher(existing=existing)

        result = publisher.publish(
            descriptors,
            lambda image: payloads[image["sha256"]],
        )

        self.assertEqual(result, {
            "existing": 10,
            "uploaded": 20,
            "commits": 1,
        })

    def test_existing_image_conflict(self):
        descriptors, payloads = images(1)
        key = next(iter(descriptors))

        publisher = self.publisher(existing={
            key: {
                "type": "blob",
                "mode": "100644",
                "sha": "0" * 40,
            }
        })

        with self.assertRaises(ValueError):
            publisher.publish(
                descriptors,
                lambda image: payloads[image["sha256"]],
            )

        self.assertEqual(publisher.calls, [])

    def test_blob_integrity_failure(self):
        descriptors, payloads = images(1)
        publisher = self.publisher(conflict=True)

        with self.assertRaises(ValueError):
            publisher.publish(
                descriptors,
                lambda image: payloads[image["sha256"]],
            )

        self.assertEqual(
            [path for _, path, _ in publisher.calls],
            ["blobs"],
        )

    def test_concurrent_branch_change(self):
        descriptors, payloads = images(3)
        publisher = self.publisher(change_head=True)

        with self.assertRaises(BlockingIOError):
            publisher.publish(
                descriptors,
                lambda image: payloads[image["sha256"]],
            )

        self.assertFalse(any(
            method == "PATCH"
            for method, _, _ in publisher.calls
        ))

    def test_authorization_withdrawal(self):
        descriptors, payloads = images(3)
        publisher = self.publisher()

        def guard():
            if publisher.calls:
                raise PermissionError("Editorial authorization withdrawn")

        publisher.guard = guard

        with self.assertRaises(PermissionError):
            publisher.publish(
                descriptors,
                lambda image: payloads[image["sha256"]],
            )

        self.assertFalse(any(
            method == "PATCH"
            for method, _, _ in publisher.calls
        ))

    def test_publisher_without_recovery_rejected(self):
        transport = GamingGitHub(
            branch="lab/gaming-catalog-v2",
            request=Mock(),
            publish_authorized=True,
        )

        with self.assertRaises(RuntimeError):
            GroupedMedia(transport)

        transport.request.assert_not_called()

    def test_read_only_transport(self):
        transport = GamingGitHub(
            branch="lab/gaming-catalog-v2",
            request=Mock(),
        )

        with self.assertRaises(PermissionError):
            GroupedMedia(transport)

    def test_production_branch_rejected(self):
        transport = GamingGitHub(
            branch="21",
            request=Mock(),
            publish_authorized=True,
        )

        with self.assertRaises(PermissionError):
            GroupedMedia(transport)
