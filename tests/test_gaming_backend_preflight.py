"""C14 directed checks; no device, credential or network access."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lib import gaming_backend_preflight as preflight, gaming_github


class BackendPreflightTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        self.root = self.profile / preflight.RUNTIME_DIR
        for path in (self.root, self.root / "spool", self.profile / "gaming-catalog-v2"):
            path.mkdir(mode=0o700)
        self.config = {"role": "CLIENT", "branch": gaming_github.LAB_BRANCH,
                       "library_id": "lab", "public_keys": {"lab": "lab.pem"}}
        self.put("lab.pem", "synthetic public data")
        self.save()

    def put(self, name, data):
        path = self.root / name
        path.write_text(data)
        path.chmod(0o600)
        return path

    def save(self):
        return self.put("config.json", json.dumps(self.config))

    def test_client_layout_and_offline_runtime_initialization(self):
        with patch.object(preflight.gaming_catalog_runtime, "configured") as runtime, \
                patch.object(preflight, "verify_ed25519") as signature:
            preflight.check(self.profile)
        self.assertEqual(runtime.call_args.args[2], self.root / "config.json")
        signature.assert_called_once_with()

    def test_client_cannot_publish_or_select_production(self):
        self.config["publish_token"] = "synthetic"
        self.save()
        with self.assertRaises(ValueError):
            preflight.validate_layout(self.profile)
        del self.config["publish_token"]
        self.config["branch"] = "21"
        self.save()
        with self.assertRaises(ValueError):
            preflight.validate_layout(self.profile)

    def test_unsafe_config_and_key_reference_rejected(self):
        self.save().chmod(0o644)
        with self.assertRaises(ValueError):
            preflight.validate_layout(self.profile)
        self.config["public_keys"] = {"lab": "../lab.pem"}
        self.save()
        with self.assertRaises(ValueError):
            preflight.validate_layout(self.profile)

    def test_master_export_layout_and_no_local_journal(self):
        self.config.update(role="MASTER", **preflight.MASTER_PATHS)
        (self.root / "inbox").mkdir(mode=0o700)
        self.put("baseline.json", "{}")
        self.put("confirmed.json", "{}")
        self.save()
        self.assertEqual(preflight.validate_layout(self.profile), self.root / "config.json")
        self.config["journal_root"] = "journal"
        self.save()
        with self.assertRaises(ValueError):
            preflight.validate_layout(self.profile)

    def test_rfc8032_vector(self):
        preflight.verify_ed25519()


if __name__ == "__main__":
    unittest.main()
