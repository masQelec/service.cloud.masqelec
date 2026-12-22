import copy
import json
import stat
import unittest

from unittest.mock import patch

from lib import gaming_inventory_export as exporter
from lib import gaming_navigation as nav

import test_gaming_navigation as fixtures


class InventoryExportTests(unittest.TestCase):

    setUp = fixtures.NavigationTests.setUp
    local_images = staticmethod(
        fixtures.NavigationTests.local_images
    )
    inventory = staticmethod(
        fixtures.NavigationTests.inventory
    )

    ROM = "roms/snes/Maerchen Adventure Cotton 100%.sfc"

    def publish(self):
        indexed = self.inventory([
            self.ROM,
            "roms/gba/A.gba",
            "ports_scripts/Example.sh",
        ])

        self.master.publish(self.remote, indexed)

        return self.master.read()

    def test_authenticated_mapping(self):
        view = self.publish()

        result = exporter.build_mapping(view)

        self.assertEqual(
            set(result),
            {"library", "generation", "games"},
        )

        self.assertEqual(result["library"], nav.LIBRARY)

        self.assertEqual(
            result["generation"],
            view["manifest"]["generation"],
        )

        self.assertEqual(len(result["games"]), 2)

        gc_id = nav.game_id(self.ROM)

        self.assertEqual(
            result["games"][self.ROM],
            {
                "gc_id": gc_id,
                "resource_revision":
                    view["index"]["games"][gc_id][
                        "resource_revision"
                    ],
            },
        )

        self.assertNotIn(
            "ports_scripts/Example.sh",
            result["games"],
        )

    def test_unsigned_inventory_rejected(self):
        view = self.publish()
        del view["binding"]

        with self.assertRaises(ValueError):
            exporter.build_mapping(view)

    def test_modified_index_rejected(self):
        view = copy.deepcopy(self.publish())

        gc_id = nav.game_id(self.ROM)

        view["index"]["games"][gc_id]["title"] = "Tampered"

        with self.assertRaises(ValueError):
            exporter.build_mapping(view)

    def test_modified_resolver_rejected(self):
        view = copy.deepcopy(self.publish())

        gc_id = nav.game_id(self.ROM)

        view["resolver"]["paths"][gc_id] = (
            "roms/snes/Other.sfc"
        )

        with self.assertRaises(ValueError):
            exporter.build_mapping(view)

    def test_client_rejected(self):
        with patch.object(
            exporter.os, "geteuid", return_value=0
        ), patch.object(
            exporter.gaming_editorial,
            "role",
            return_value="CLIENT",
        ):
            with self.assertRaises(PermissionError):
                exporter.export_mapping()

    def test_unknown_role_rejected(self):
        with patch.object(
            exporter.os, "geteuid", return_value=0
        ), patch.object(
            exporter.gaming_editorial,
            "role",
            return_value="UNKNOWN",
        ):
            with self.assertRaises(PermissionError):
                exporter.export_mapping()

    def test_non_root_rejected(self):
        with patch.object(
            exporter.os, "geteuid", return_value=1000
        ):
            with self.assertRaises(PermissionError):
                exporter.export_mapping()

    def test_atomic_private_export(self):
        view = self.publish()

        destination = (
            self.master.directory / "producer-export"
        )

        destination.mkdir(mode=0o700, exist_ok=True)
        exporter._private_dir(destination)

        target = destination / "inventory-mapping.json"

        expected = exporter.build_mapping(view)

        exporter._replace_private(
            target,
            exporter.c.encode(expected),
        )

        self.assertEqual(
            json.loads(target.read_text()),
            expected,
        )

        self.assertEqual(
            stat.S_IMODE(target.stat().st_mode),
            0o600,
        )

        self.assertEqual(
            stat.S_IMODE(destination.stat().st_mode),
            0o700,
        )

        self.assertEqual(
            target.stat().st_uid,
            exporter.os.geteuid(),
        )


if __name__ == "__main__":
    unittest.main()
