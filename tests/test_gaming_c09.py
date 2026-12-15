import configparser
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from lib.gaming_inventory import RemoteProof
from lib.gaming_inventory_baseline import build_baseline, confirmed_inventory
from lib.gaming_resources import ROOTS, Resource
from tools import gaming_native_reader_pilot as reader


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.listings = {root: [] for root in ROOTS}
        self.listings["roms"] = [dict(Path="roms/gba/synthetic.bin", Size=4, IsDir=False)]
        self.history = Resource("roms/gba/synthetic.bin", 4, "1" * 64)

    def build(self, proof=None):
        return build_baseline(self.listings, historical_receipts=[self.history], proof=proof,
                              captured_at="2026-12-15T00:00:00+00:00", journal_revision=0)

    def test_native_scope_prefix_and_historical_hash_never_authorize_launch(self):
        result = self.build()
        self.assertEqual(result["generation"], self.build()["generation"])
        row = result["entries"][self.history.path]
        self.assertEqual("pending_verification", row["state"])
        self.assertEqual(self.history.sha256, row["historical_sha256"])
        self.assertNotIn("sha256", row)
        self.listings["roms"][0]["Path"] = "gba/synthetic.bin"
        with self.assertRaises(ValueError):
            self.build()

    def test_content_proof_and_only_contiguous_confirmed_overlays(self):
        current = Resource(self.history.path, 4, "2" * 64)
        baseline = self.build((current, RemoteProof("present", 4, current.sha256)))
        self.assertEqual(current.sha256, baseline["entries"][current.path]["sha256"])
        self.assertEqual({}, confirmed_inventory(baseline, {"revision": 1, "operations": [
            {"revision": 1, "operation": "remove", "path": current.path}]})["entries"])
        with self.assertRaises(ValueError):
            confirmed_inventory(baseline, {"revision": 2, "operations": []})
        with self.assertRaises(ValueError):
            self.build((current, RemoteProof("present", 4, "3" * 64)))


class NativeReaderTests(unittest.TestCase):
    def test_profile_separation_and_pinned_scope_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            local = configparser.ConfigParser(interpolation=None)
            local["probe"] = {"type": "crypt", "remote": "/nonexistent"}
            reader.write_ini(root / "fixture-crypt.conf", local)
            reader.prepare_role(root, "master", "owner-drive", "isolated-folder", "public-app")
            reader.prepare_role(root, "client", "owner-drive", "isolated-folder", "public-app")
            master = reader.private_ini(root / "master.conf")
            master["reader"]["token"] = json.dumps({"access_token": "fixture", "refresh_token": "fixture"})
            reader.write_ini(root / "master.conf", master)
            reader.checked_role(root, "master")
            with self.assertRaises(ValueError):
                reader.checked_role(root, "client")
            master["reader"]["root_folder_id"] = "other-folder"
            reader.write_ini(root / "master.conf", master)
            with self.assertRaises(ValueError):
                reader.checked_role(root, "master")

    def test_revocation_requires_provider_denial_not_transport_or_expiry(self):
        def result(message):
            return subprocess.CompletedProcess([], 1, b"", message.encode())

        self.assertTrue(reader.access_denied(result("403 status: 403 : accessDenied")))
        self.assertTrue(reader.access_denied(result("provider issue itemNotFound")))
        self.assertFalse(reader.access_denied(result("401 InvalidAuthenticationToken (accessDenied)")))
        self.assertFalse(reader.access_denied(result("transport timed out near id 403")))
