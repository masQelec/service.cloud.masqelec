"""Common unsigned draft and resource provider are not a Galaxy registry."""
import io
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from lib import native_port_manifest as native, gaming_native_navigation as nn, gaming_navigation as nav
from lib.gaming_native_tree import VerifiedTree


def draft():
    payload = b"synthetic data for a different engine"
    entries = [{"kind": "directory", "path": "embedded"},
               {"kind": "directory", "path": "embedded/empty"},
               {"kind": "directory", "path": "gamedata"},
               {"kind": "file", "path": "gamedata/data.bin", "bytes": len(payload),
                "sha256": native.sha(payload)}]
    rev = native.sha(native.canonical(entries))
    return {"schema": native.SCHEMA, "port_id": "sample-engine-port", "title": "Synthetic test",
            "platform": "ports", "variant": "v1", "revision": rev,
            "remote_root": "ports/sample/revisions/" + rev,
            "engine": {"name": "sample.aarch64", "abi": "aarch64", "adapter": "sample-1",
                       "sha256": "a" * 64}, "runtime_targets": ["Amlogic-ng.arm"],
            "entries": entries, "data_bytes": len(payload)}, payload


class GenericNative(unittest.TestCase):
    def test_candidate_not_accreditation(self):
        body, _ = draft()
        self.assertEqual(native.validate_structure(body), body)
        self.assertNotEqual(nn.game_id(nav.LIBRARY, body["port_id"], body["variant"]),
                            nn.game_id(nav.LIBRARY, native.PORT, "RMGE01-r0-s1"))
        with self.assertRaises(ValueError):
            native.validate(body)
        with self.assertRaises(ValueError):
            nn.row(body)

    def test_tree_without_galaxy_marker(self):
        body, payload = draft()
        native.validate_structure(body)

        class Source:
            def check(self): pass
            def verify(self, name, size): pass
            @contextmanager
            def open(self, name, size):
                yield io.BytesIO(payload)

        with TemporaryDirectory() as tmp:
            tree = VerifiedTree(SimpleNamespace(port=body), Source(), Path(tmp))
            try:
                self.assertIn("embedded/empty", tree.directories())
                self.assertEqual(tree.read("gamedata/data.bin", 0, len(payload)), payload)
            finally:
                tree.close()

    def test_reject_wrong_revision_and_paths(self):
        body, _ = draft()
        for change in ({"remote_root": "../escape"}, {"data_bytes": 1},
                       {"engine": dict(body["engine"], name="../exec")}, {"runtime_targets": ["unknown"]},
                       {"revision": "b" * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                native.validate_structure(dict(body, **change))
        for path in ("gamedata/../outside", "gamedata/DATA.BIN", "gamedata/exe\\file"):
            entries = sorted(body["entries"] + [{"path":path, "kind":"file", "bytes":0,
                                                   "sha256":native.sha(b"")}], key=lambda x:x["path"])
            with self.subTest(path=path), self.assertRaises(ValueError):
                native.validate_entries(entries, prepared_marker=False)

    def test_build_deterministic_unsigned_draft(self):
        body, _ = draft()
        spec = {k: body[k] for k in ("port_id","title","variant","engine","runtime_targets","entries")}
        spec["remote_slug"] = "sample"
        self.assertEqual(native.draft(spec), body)
        # Reordering entries, even if the same set, is not canonical.
        with self.assertRaises(ValueError):
            native.draft(dict(spec, entries=list(reversed(spec["entries"]))))

    def test_worker_writes_unsigned_draft_and_rejects_signing(self):
        import subprocess
        import sys

        body, _ = draft()
        spec = {k: body[k] for k in ("port_id","title","variant","engine","runtime_targets","entries")}
        spec["remote_slug"] = "sample"
        worker = Path(__file__).resolve().parents[1] / "tools/gaming_native_prepare.py"
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "spec.json"
            data.write_bytes(native.canonical(spec))
            args = [sys.executable, str(worker), "--draft-spec", str(data)]
            report = subprocess.run(args + ["--output", str(root/"out")],
                                    capture_output=True, check=True, timeout=5)
            self.assertIn(b"SIGNED=FALSE", report.stdout)
            self.assertEqual(native.decode((root/"out/native-draft.json").read_bytes()), body)
            rejected = subprocess.run(args + ["--output", str(root/"reject"), "--authorize-sign",
                                              "--signing-key", str(root/"missing"),
                                              "--public-key", str(root/"missing")],
                                      capture_output=True, timeout=5)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertFalse((root/"reject").exists())
