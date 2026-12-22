import tempfile
import unittest

from pathlib import Path

from lib import gaming_navigation as nav
from lib.gaming_resources import relative_path


ROM = "roms/snes/Maerchen Adventure Cotton 100%.sfc"


class ResourcePercentTests(unittest.TestCase):

    def test_literal_percent(self):
        for path in (
            ROM,
            "roms/gba/Game 50% Complete.gba",
            "roms/nes/100%.nes",
        ):
            with self.subTest(path=path):
                self.assertEqual(relative_path(path), path)

    def test_encoded_paths_rejected(self):
        for path in (
            "roms/gba/a%2Fb",
            "roms/gba/a%2fb",
            "roms/gba/%2e%2e/file.gba",
            "roms/gba/%252e/file.gba",
            "roms/gba/%00.gba",
            "roms/gba/%5c.gba",
            "roms/gba/%41.gba",
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    relative_path(path)

    def test_existing_path_protections(self):
        for path in (
            "/roms/gba/game.gba",
            "roms/gba/../game.gba",
            "roms/gba/./game.gba",
            "roms/gba//game.gba",
            "roms/gba/a\\b.gba",
            "roms/gba/a:b.gba",
            "roms/gba/a?b.gba",
            "roms/gba/a#b.gba",
            "roms/gba/a\x00b.gba",
        ):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    relative_path(path)

    def test_inventory_and_navigation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            for directory in (
                "roms", "bios", "ports", "ports_scripts"
            ):
                (root / directory).mkdir()

            game = root / ROM
            game.parent.mkdir()
            game.write_bytes(b"synthetic-rom")

            versions = {}

            paths = list(
                nav.walk_slot(root, versions=versions)
            )

            self.assertIn(ROM, paths)

            indexed = nav.index(
                paths,
                versions=versions,
                resolver=True,
            )

            gc_id = nav.game_id(ROM)

            self.assertIn(gc_id, indexed["games"])

            row = indexed["games"][gc_id]

            self.assertEqual(row["relative_path"], ROM)
            self.assertEqual(row["platform"], "snes")
            self.assertEqual(row["format"], "sfc")
            self.assertEqual(
                row["resource_revision"],
                versions[ROM],
            )


if __name__ == "__main__":
    unittest.main()
