"""A fake Contents API tests selection and race handling; no HTTP calls."""
import base64
import json
import unittest
from unittest.mock import Mock

from lib.gaming_catalog import MANIFEST
from lib.gaming_github import GamingGitHub, RAW


class GamingGitHubTests(unittest.TestCase):
    def test_client_is_read_only_in_gaming_namespace(self):
        io = Mock(return_value=(200, b"example"))
        client = GamingGitHub(branch="gaming-lab", request=io)
        self.assertEqual(client.read(MANIFEST, 100), b"example")
        method, url, headers, payload, limit = io.call_args.args
        self.assertEqual((method, headers["Accept"], payload, limit), ("GET", RAW, None, 100))
        self.assertTrue(url.endswith("/gaming/manifest.json?ref=gaming-lab"))
        with self.assertRaises(PermissionError):
            client.compare_and_swap(MANIFEST, None, b"new")
        with self.assertRaises(ValueError):
            client.read("gaming/../catalog/catalog.zip", 100)
        self.assertEqual(io.call_count, 1)

    def test_stale_manifest_and_competing_write_do_not_retry(self):
        meta = json.dumps({"type": "file", "encoding": "base64", "content": base64.b64encode(b"old").decode(),
                           "sha": "a" * 40}).encode()
        io = Mock(side_effect=[(200, meta), (200, meta), (409, b"conflict")])
        publisher = GamingGitHub(branch="gaming-lab", request=io, publish_authorized=True)
        self.assertFalse(publisher.compare_and_swap(MANIFEST, b"earlier", b"next"))
        self.assertFalse(publisher.compare_and_swap(MANIFEST, b"old", b"next"))
        self.assertEqual([call.args[0] for call in io.call_args_list], ["GET", "GET", "PUT"])
        self.assertEqual(json.loads(io.call_args.args[3])["sha"], "a" * 40)

    def test_immutable_reuse_and_conflict_do_not_upload(self):
        path = "gaming/catalogs/nes/nes_20261215_r001.zip"
        io = Mock(side_effect=[(200, b"a"), (200, b"a")])
        publisher = GamingGitHub(branch="gaming-lab", request=io, publish_authorized=True)
        publisher.put_immutable(path, b"a")
        with self.assertRaises(ValueError):
            publisher.put_immutable(path, b"b")
        self.assertEqual([call.args[0] for call in io.call_args_list], ["GET", "GET"])
