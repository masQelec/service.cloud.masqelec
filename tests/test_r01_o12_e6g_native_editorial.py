"""Signed synthetic native editorial compatibility and E6-G diagnostics."""
import copy
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_navigation as nav
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import native_port_manifest as native, gaming_squashfs_runtime as sr
from gaming_ubuntu_stage import preview_resolver
import gaming_manager_port_calibration as cal
import gaming_manager_port_profiler as pf
from test_gm_r07_port_profiler import synthetic


class Editorial(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.keys = Path(temp.name)
        self.key = self.keys / "navigation-signing.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(self.key)], check=True)
        self.key.chmod(0o600)
        self.public = subprocess.check_output(["openssl", "pkey", "-in", str(self.key), "-pubout"])
        for mock in (patch.object(native, "KEY_SHA", native.sha(self.public)),
                     patch.object(nav.r48, "KEY_SHA256", c.digest(self.public)),
                     patch.object(native, "validate", native.validate_structure)):
            mock.start()
            self.addCleanup(mock.stop)
        self.port = synthetic()[0]
        self.gid = nn.game_id(nav.LIBRARY, self.port["port_id"], self.port["variant"])
        self.index = {"schema": nav.VERSION, "library": nav.LIBRARY,
                      "games": {self.gid: nn.row(self.port)}}

    def signed(self, index, revision=1):
        raw = c.encode(index)
        manifest = dict(schema=nav.VERSION, library=nav.LIBRARY, revision=revision,
                        bytes=len(raw), generation=c.digest(raw))
        resolver = nav.resolver_object(manifest, {})
        binding = nav.sign_binding(manifest, resolver, self.keys, public_key=self.public)
        envelope = nc.sign(manifest, self.port, self.key, self.public)
        return manifest, index, resolver, binding, envelope

    def verify(self, parts):
        return nn.verify_parts(*parts, public=self.public)

    def test_signed_edit_preserves_technical_port_and_legacy(self):
        original = self.signed(self.index)
        self.assertEqual(self.verify(original), self.port)
        edited = copy.deepcopy(self.index)
        edited["games"][self.gid].update(title="Nuevo título", description="Descripción",
            images={"cover": {"sha256": "e"*64, "bytes": 10, "type": "image/png"}},
            genre="Adventure", players=2, release_date="2020-01-01", rating=0.8)
        updated = self.signed(edited, 2)
        self.assertEqual(self.verify(updated), self.port)
        self.assertEqual(nn.technical_rows(edited), nn.technical_rows(self.index))
        self.assertEqual(preview_resolver(updated[0], edited, updated[2], self.index), updated[2])
        self.assertNotEqual(updated[0]["generation"], original[0]["generation"])
        self.assertNotEqual(updated[-1], original[-1])
        with self.assertRaises((ValueError, RuntimeError)):
            self.verify((*updated[:-1], original[-1]))
        with self.assertRaises((ValueError, RuntimeError)):
            self.verify((original[0], edited, *original[2:]))

    def test_reject_signed_technical_and_unauthorized_editorial(self):
        for changes in ({"resource_revision": "a"*64}, {"platform": "psp"},
                        {"availability": "AVAILABLE"}, {"format": "iso"},
                        {"relative_path": "ports/other.zip"}, {"engine": "untrusted"},
                        {"rating": 9}, {"players": True}, {"release_date": "2020-02-31"},
                        {"description": "x"*4097}, {"images": {"bad": {}}}):
            with self.subTest(changes=changes):
                edited = copy.deepcopy(self.index)
                edited["games"][self.gid].update(changes)
                with self.assertRaises((ValueError, RuntimeError)):
                    self.verify(self.signed(edited))
                manifest, _, resolver, _, _ = self.signed(edited)
                with self.assertRaises((ValueError, RuntimeError)):
                    preview_resolver(manifest, edited, resolver, self.index)

    def test_identity_change_and_missing_native_rejected(self):
        for new in ({}, {"gc-"+"b"*32: self.index["games"][self.gid]}):
            edited = dict(self.index, games=new)
            with self.assertRaises((ValueError, RuntimeError)):
                self.verify(self.signed(edited))
            m, _, resolver, _, _ = self.signed(edited)
            with self.assertRaises(ValueError):
                preview_resolver(m, edited, resolver, self.index)


class Diagnostic(unittest.TestCase):
    def test_fault_detail_allowlist(self):
        self.assertEqual(sr.runtime_fault_detail(ValueError("MOUNT_CHANGED")), "MOUNT_CHANGED")
        self.assertEqual(sr.runtime_fault_detail(OSError("secret=/private/path")), "IO_ERROR")
        self.assertEqual(sr.runtime_fault_detail(ValueError("secret=/private/path")), "UNKNOWN_RUNTIME_FAULT")
        self.assertEqual(sr.runtime_fault_detail(subprocess.TimeoutExpired("secret", 1)), "SUBPROCESS_TIMEOUT")

    def test_running_checkpoint_preserves_fences(self):
        calls = []
        sr.running_checkpoint(lambda: calls.append("identity"), lambda: calls.append("lease"),
                              lambda: calls.append("sample"))
        self.assertEqual(calls, ["identity", "lease", "sample"])
        def lost():
            raise ValueError("MOUNT_CHANGED")
        with self.assertRaisesRegex(ValueError, "MOUNT_CHANGED"):
            sr.running_checkpoint(lambda: None, lost, lambda: self.fail("sample after lost fence"))

    def test_comparison_does_not_conflate_repeated_demand_with_payload(self):
        size = 8*4*1024**2
        full = pf.full(size)
        body = {"identity":{"parent_evidence_id":"a"*64},
                "windows":{"block_demand":{"rows":[[5, 1, 100], [6, 1, 200], [54, 2, 300], [55, 3, 400]]}}}
        rows = cal.early_demand_coverage(size, full, [(body, {})])
        self.assertEqual(rows[0]["observed_demand_bytes"], 600)
        self.assertEqual(rows[0]["unique_demand_blocks"], 2)
        self.assertEqual(rows[0]["preload_coverage_ppm"], 1000000)


if __name__ == "__main__":
    unittest.main()
