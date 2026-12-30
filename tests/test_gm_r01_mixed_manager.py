"""Mixed Manager transaction: real Git and Ed25519 with an isolated test registry.

The test-only registry admits a tiny synthetic port. Production registry and
key pins remain unchanged; the actual revision-17 check is run on Ubuntu.
"""
import unittest
from unittest.mock import patch
from lib import gaming_catalog as c, gaming_navigation as nav
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import native_port_manifest as native
from gaming_manager import build_candidate
from gaming_manager_desktop_model import Library
from gaming_manager_operations import edit_candidate, signed_commit
from gaming_manager_publish import prepare_commit
from gaming_manager_batch import batch
from gaming_native_navigation import prepare
from gaming_ubuntu_stage import GitBaseline, validate_baseline, preview_resolver, write_file
import test_r26_gaming_manager_operations as fixtures
from test_r26_native_generic import draft


class MixedManager(unittest.TestCase):
    setUp = fixtures.OperationsTests.setUp
    git = fixtures.OperationsTests.git
    scan = fixtures.OperationsTests.scan

    def mixed(self):
        fixtures.OperationsTests.prepare(self)
        lib = fixtures.OperationsTests.load(self)
        lib.public = self.public
        signed = signed_commit(lib, lib.manifest["generation"], self.keys,
                               self.root / "signed16", self.scan)
        port, _ = draft()
        self.port = port
        pin = patch.object(native, "KEY_SHA", native.sha(self.public))
        registry = patch.object(native, "validate", side_effect=lambda body: native.validate_structure(body))
        for p in (pin, registry):
            p.start()
            self.addCleanup(p.stop)
        self.git("checkout", "--detach", signed["commit"])
        m = lib.manifest
        self.key16 = self.keys / "navigation-signing.pem"
        path = nc.object_path(m)
        write_file(self.repo, path, nc.sign(m, port, self.key16, self.public))
        self.git("add", path)
        self.git("commit", "-qm", "test native sidecar")
        self.base16 = GitBaseline(self.repo, self.git("rev-parse", "HEAD").decode().strip())
        report = prepare(self.base16, self.public, self.key16, self.root / "mixed17",
                         expected_count=1, expected_generation=m["generation"])
        self.mixed_ref = report["commit"]
        self.mixed_base = GitBaseline(self.repo, self.mixed_ref)
        self.native_gid = report["game"]
        return Library.load(self.repo, self.mixed_ref, self.key)

    def test_load_and_search_both_contracts(self):
        lib = self.mixed()
        self.assertEqual(len(lib.games), 2)
        self.assertEqual(len(lib.resolver), 1)
        self.assertEqual(lib.games[self.native_gid], nn.row(self.port))
        self.assertEqual(lib.select("Synthetic test"), [self.native_gid])
        with self.assertRaises(ValueError):
            nav.validate_resolver(lib.manifest, {"games": lib.games}, nav.resolver_object(lib.manifest, lib.resolver))

    def test_import_edit_seal_prepare_publication_preserves_native(self):
        initial = self.mixed()
        (self.mount / "roms/gba/B.gba").write_bytes(b"added ROM fixture")
        build_candidate(self.mixed_base, self.public, self.scan, self.root / "next")
        lib = Library.load(self.repo, self.mixed_ref, self.key, self.root / "next")
        lib.public = self.public
        self.assertEqual(len(lib.games), 3)
        self.assertEqual(len(lib.resolver), 2)
        self.assertEqual(lib.games[self.native_gid], initial.games[self.native_gid])
        out = self.root / "edited"
        edit_candidate(lib, self.gid, lib.manifest["generation"], {"title": "Changed ROM"}, {}, out)
        lib = Library.load(self.repo, self.mixed_ref, self.key, out)
        lib.public = self.public
        self.assertEqual(lib.games[self.gid]["title"], "Changed ROM")
        self.assertEqual(lib.games[self.native_gid], initial.games[self.native_gid])
        with self.assertRaisesRegex(ValueError, "NATIVE_EDITORIAL_REQUIRES_MANIFEST_WORKFLOW"):
            edit_candidate(lib, self.native_gid, lib.manifest["generation"], {"title": "Altered"}, {}, self.root / "invalid")
        result = signed_commit(lib, lib.manifest["generation"], self.keys, self.root / "sealed", self.scan)
        signed = GitBaseline(self.repo, result["commit"])
        m, index, resolver, port, raw = nn.verify(signed, self.public)
        self.assertEqual(port, self.port)
        self.assertEqual(index["games"], lib.games)
        self.assertEqual(resolver["paths"], lib.resolver)
        self.assertNotEqual(raw, self.mixed_base.read(nc.object_path(initial.manifest), nc.LIMIT))
        (self.root / "publication").mkdir(mode=0o700)
        published = prepare_commit(self.repo, self.mixed_ref, result["commit"], self.public,
                                   None, None, self.scan, self.root / "publication")
        self.assertFalse(published["published"])
        self.assertEqual(nn.verify(GitBaseline(self.repo, published["commit"]), self.public)[:4],
                         (m, index, resolver, port))
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.base16.ref)
        self.assertEqual(self.db.read_bytes(), self.before)

    def test_native_download_is_not_rom_download(self):
        self.mixed()
        report = batch(self.mixed_base, self.public, None, None, self.root / "batch",
                       gids=[self.native_gid])
        self.assertEqual(report["games"][self.native_gid], {"status": "DEPENDENCIES_UNVERIFIED"})

    def test_missing_tampered_and_wrong_generation_fail_closed(self):
        lib = self.mixed()
        original = self.mixed_base.read
        path = nc.object_path(lib.manifest)
        old, _, _ = validate_baseline(self.base16, self.public)
        raw = original(path, nc.LIMIT)
        envelope = c.decode(raw)
        signature = envelope["signature"]
        envelope["signature"] = ("A" if signature[0] != "A" else "B") + signature[1:]
        for bad in (None, c.encode(envelope), self.base16.read(nc.object_path(old), nc.LIMIT)):
            with self.subTest(bad=bad is None):
                self.mixed_base.read = lambda p, limit: bad if p == path else original(p, limit)
                with self.assertRaises((ValueError, OSError, TypeError, KeyError)):
                    validate_baseline(self.mixed_base, self.public)
        self.mixed_base.read = original
        index = {"schema": nav.VERSION, "library": nav.LIBRARY, "games": lib.games}
        changed = dict(index, games={g: r for g, r in lib.games.items() if g != self.native_gid})
        with self.assertRaisesRegex(ValueError, "NATIVE_SELECTION_CHANGED"):
            preview_resolver(lib.manifest, changed, nav.resolver_object(lib.manifest, lib.resolver), index)


if __name__ == "__main__":
    unittest.main()
