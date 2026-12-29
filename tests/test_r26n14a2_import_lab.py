"""Exercise the lab against real Cloud C13 code and synthetic local data."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lib import gaming_catalog as c, gaming_navigation as nav
from tools import r26n14a2_import_lab as lab


class ImportLabTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "output"
        self.output.mkdir()
        self.generation = "a" * 64
        self.revision = "b" * 64
        self.paths = ["roms/nes/a.nes", "roms/gba/b.gba"]
        self.ids = [nav.game_id(path) for path in self.paths]
        self.mapping = {"library": nav.LIBRARY, "generation": self.generation,
                        "games": {p: {"gc_id": i, "resource_revision": self.revision}
                                  for p, i in zip(self.paths, self.ids)}}
        self.body = b"\x89PNG\r\n\x1a\nSynthetic fixture"
        self.image = {"sha256": c.digest(self.body), "bytes": len(self.body), "type": "image/png"}

    def batch(self, identity, *, revision=None, body=None):
        raw = c.encode({"schema": 2, "library": nav.LIBRARY, "inventory_generation": self.generation,
                        "games": {identity: {"resource_revision": revision or self.revision,
                                            "metadata": {"title": "Synthetic title"},
                                            "images": {"cover": self.image}}}})
        sha = c.digest(raw)
        folder = self.output / sha
        target = folder / c.media_path(self.image)
        target.parent.mkdir(parents=True)
        target.write_bytes(self.body if body is None else body)
        (folder / "editorial.json").write_bytes(raw)
        return sha, 1

    def run_lab(self, batches):
        return lab.validate_batches(self.mapping, self.output, batches, self.root, log=lambda _: None)

    def test_merge_ack_replay_and_cross_batch_dedup(self):
        batches = [self.batch(i) for i in self.ids]
        stats = self.run_lab(batches)
        self.assertEqual(stats["APPLIED"], 2)
        self.assertEqual(stats["REPLAY_UNCHANGED"], 2)
        self.assertEqual(stats["UNIQUE_MEDIA_OBJECTS"], 1)
        self.assertEqual(stats["IMAGE_REFERENCES"], 2)
        self.assertEqual(stats["UNIQUE_MEDIA_BYTES"], len(self.body))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["output"])

    def test_rejects_bad_image(self):
        batch = self.batch(self.ids[0], body=b"corrupt")
        with self.assertRaisesRegex(ValueError, "IMPORT_STATES"):
            self.run_lab([batch])

    def test_rejects_stale_revision(self):
        batch = self.batch(self.ids[0], revision="c" * 64)
        with self.assertRaisesRegex(ValueError, "IMPORT_STATES"):
            self.run_lab([batch])

    def test_rejects_repeated_game(self):
        batch = self.batch(self.ids[0])
        with self.assertRaisesRegex(ValueError, "BATCH_GAMES"):
            self.run_lab([batch, batch])

    def test_rejects_changed_mapping_identity(self):
        self.mapping["games"][self.paths[0]]["gc_id"] = self.ids[1]
        with self.assertRaisesRegex(ValueError, "GAME_ID_MISMATCH"):
            self.run_lab([])
