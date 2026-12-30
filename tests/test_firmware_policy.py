# -*- coding: utf-8 -*-

import sys
import unittest

from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "service.cloud.masqelec")
)

from lib import firmware_policy as policy


class FirmwarePolicyTests(unittest.TestCase):

    def test_director_generation(self):

        self.assertEqual(
            policy.FIRMWARE_GENERATION, "21"
        )

    def test_ng_route(self):

        route = policy.route_for_target(
            "Amlogic-ng.arm"
        )

        self.assertEqual(route.remote, "masqelec")
        self.assertEqual(route.device, "Amlogic-ng")
        self.assertEqual(route.architecture, "arm")

        self.assertEqual(
            route.manifest,
            "masqelec/firmware/21/"
            "Amlogic-ng.arm/manifest.json",
        )

        self.assertEqual(
            route.signature,
            "masqelec/firmware/21/"
            "Amlogic-ng.arm/manifest.sig",
        )

        self.assertEqual(
            route.releases,
            "masqelec/firmware/21/"
            "Amlogic-ng.arm/releases",
        )

    def test_ne_route(self):

        route = policy.route_for_target(
            "Amlogic-ne.aarch64"
        )

        self.assertEqual(route.device, "Amlogic-ne")
        self.assertEqual(route.architecture, "aarch64")

        self.assertEqual(
            route.directory,
            "masqelec/firmware/21/"
            "Amlogic-ne.aarch64",
        )

    def test_future_director_generation(self):

        route = policy.build_route(
            "22", "Amlogic-ng.arm"
        )

        self.assertEqual(
            route.directory,
            "masqelec/firmware/22/Amlogic-ng.arm",
        )

        # La construccion de una ruta futura
        # no modifica el director actual.
        self.assertEqual(
            policy.FIRMWARE_GENERATION, "21"
        )

    def test_invalid_generations(self):

        for value in (
            None, True, 21, "", "0", "021",
            "100", "../21", "21/22", "develop",
            "21.3", "21\n", "２１"
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    policy.FirmwarePolicyError
                ):
                    policy.build_route(
                        value, "Amlogic-ng.arm"
                    )

    def test_invalid_targets(self):

        for value in (
            None, True, [], "",
            "Amlogic-ng",
            "Amlogic-ne",
            "Amlogic-ng.aarch64",
            "Amlogic-ne.arm",
            "Amlogic-ce.arm",
            "../Amlogic-ng.arm",
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    policy.FirmwarePolicyError
                ):
                    policy.route_for_target(value)

    def test_packaged_runtime_enabled(self):

        self.assertIs(
            policy.RUNTIME_ENABLED, True
        )

    def test_no_legacy_route(self):

        for target in policy.SUPPORTED_TARGETS:
            route = policy.route_for_target(target)

            self.assertNotIn(
                "/update/", route.directory
            )


if __name__ == "__main__":
    unittest.main()
