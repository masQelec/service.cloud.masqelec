import io
import json
import unittest
import urllib.error

from unittest.mock import Mock, patch

from lib import gaming_catalog as c
from lib import gaming_github as github
from lib import gaming_github_batch as batch


class TreeRepairTests(unittest.TestCase):

    def setUp(self):
        self.transport = Mock()
        self.transport.publish_authorized = True
        self.transport.branch = "lab/gaming-catalog-v2"
        self.transport.blob_recovery = Mock()

        self.guard = Mock()

        self.publisher = batch.GroupedMedia(
            self.transport,
            guard=self.guard,
            log=lambda message: None,
        )

        self.root = "a" * 40
        self.raw = b"immutable-object-one"
        self.sha = batch.git_blob_sha(self.raw)

        self.path = "gaming/test/object-one"

        self.changes = [{
            "path": self.path,
            "mode": "100644",
            "type": "blob",
            "sha": self.sha,
        }]

        self.tree = {
            "sha": "b" * 40,
            "truncated": False,
        }

        self.loader = Mock(return_value=self.raw)

    def rejected(self, sha):
        return 422, c.encode({
            "invalid_blob": sha,
        })

    def accepted(self, document):
        return 201, c.encode(document)

    def endpoints(self):
        return [
            call.args[1].rsplit("/", 1)[-1]
            for call in self.transport.request.call_args_list
        ]

    def publish(self):
        return self.publisher.create_tree(
            self.root,
            self.changes,
            self.loader,
        )

    def test_normal_tree_no_repair(self):
        self.transport.request.return_value = (
            self.accepted(self.tree)
        )

        self.assertEqual(self.publish(), self.tree)
        self.assertEqual(self.endpoints(), ["trees"])
        self.loader.assert_not_called()

    def test_repair_one_blob(self):
        self.transport.request.side_effect = [
            self.rejected(self.sha),
            self.accepted({"sha": self.sha}),
            self.accepted(self.tree),
        ]

        self.assertEqual(self.publish(), self.tree)

        self.assertEqual(
            self.endpoints(),
            ["trees", "blobs", "trees"],
        )

        self.loader.assert_called_once_with(self.path)

    def test_repair_multiple_blobs(self):
        second = b"immutable-object-two"
        second_sha = batch.git_blob_sha(second)

        self.changes.append({
            "path": "gaming/test/object-two",
            "mode": "100644",
            "type": "blob",
            "sha": second_sha,
        })

        self.loader.side_effect = [self.raw, second]

        self.transport.request.side_effect = [
            self.rejected(self.sha),
            self.accepted({"sha": self.sha}),
            self.rejected(second_sha),
            self.accepted({"sha": second_sha}),
            self.accepted(self.tree),
        ]

        self.assertEqual(self.publish(), self.tree)

        self.assertEqual(
            self.endpoints(),
            ["trees", "blobs", "trees", "blobs", "trees"],
        )

    def test_repeated_rejection_stops(self):
        self.transport.request.side_effect = [
            self.rejected(self.sha),
            self.accepted({"sha": self.sha}),
            self.rejected(self.sha),
        ]

        with self.assertRaises(OSError):
            self.publish()

        self.assertEqual(
            self.endpoints(),
            ["trees", "blobs", "trees"],
        )

    def test_unknown_sha_rejected(self):
        self.transport.request.return_value = (
            self.rejected("c" * 40)
        )

        with self.assertRaises(ValueError):
            self.publish()

        self.assertEqual(self.endpoints(), ["trees"])
        self.loader.assert_not_called()

    def test_corrupted_local_content(self):
        self.transport.request.return_value = (
            self.rejected(self.sha)
        )

        self.loader.return_value = b"corrupted"

        with self.assertRaises(ValueError):
            self.publish()

        self.assertEqual(self.endpoints(), ["trees"])

    def test_wrong_repaired_sha(self):
        self.transport.request.side_effect = [
            self.rejected(self.sha),
            self.accepted({"sha": "c" * 40}),
        ]

        with self.assertRaises(ValueError):
            self.publish()

        self.assertEqual(
            self.endpoints(), ["trees", "blobs"]
        )

    def test_unclassified_422_not_repaired(self):
        self.transport.request.return_value = (
            422, b'{"message":"Other error"}'
        )

        with self.assertRaises(OSError):
            self.publish()

        self.loader.assert_not_called()

    def test_http_502_not_repaired(self):
        self.transport.request.return_value = (
            502, b""
        )

        with self.assertRaises(OSError):
            self.publish()

        self.loader.assert_not_called()

    def test_authorization_withdrawal(self):

        def withdraw(*args):
            self.guard.side_effect = PermissionError(
                "Authorization withdrawn"
            )
            return self.rejected(self.sha)

        self.transport.request.side_effect = withdraw

        with self.assertRaises(PermissionError):
            self.publish()

        self.assertEqual(self.endpoints(), ["trees"])


class Http422Tests(unittest.TestCase):

    def request_error(self, message, endpoint="trees"):
        error = urllib.error.HTTPError(
            batch.API + endpoint,
            422,
            "Unprocessable Entity",
            {},
            io.BytesIO(json.dumps({
                "message": message,
            }).encode()),
        )

        opener = Mock()
        opener.open.side_effect = error

        with patch(
            "urllib.request.build_opener",
            return_value=opener,
        ), patch(
            "lib.gaming_github_backoff.PublicationBackoff"
        ):
            request = github.https_contents_request(
                publish_token="test-token"
            )

            return request(
                "POST",
                batch.API + endpoint,
                {"Accept": batch.META},
                b"{}",
                8192,
            )

    def test_real_error_message_parsed(self):
        sha = "a" * 40

        status, raw = self.request_error(
            "tree.sha " + sha + " is not a valid blob"
        )

        self.assertEqual(status, 422)
        self.assertEqual(
            c.decode(raw),
            {"invalid_blob": sha},
        )

    def test_unrelated_error_not_parsed(self):
        self.assertEqual(
            self.request_error("Invalid tree"),
            (422, b""),
        )

    def test_wrong_endpoint_not_parsed(self):
        self.assertEqual(
            self.request_error(
                "tree.sha " + "a" * 40
                + " is not a valid blob",
                endpoint="commits",
            ),
            (422, b""),
        )

    def test_malformed_sha_not_parsed(self):
        self.assertEqual(
            self.request_error(
                "tree.sha invalid is not a valid blob"
            ),
            (422, b""),
        )


if __name__ == "__main__":
    unittest.main()
