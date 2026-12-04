# -*- coding: utf-8 -*-

import copy
import json
import unittest

from lib import firmware_manifest as manifest
from lib import firmware_version as version


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"

BUILD = "20261202173411"


def fixture(target=NG):

    device, architecture = target.split(".")

    return {
        "schema": 1,
        "distribution": "KodiELEC",
        "kodi_generation": 21,
        "enabled": True,
        "target": target,
        "device": device,
        "architecture": architecture,
        "release_sequence": 1,
        "version": "21.3",
        "build": BUILD,
        "build_id": "a" * 40,
        "minimum_addon_version": "2.3.11",
        "source_versions": [
            "21.2.1",
            "21.2.5",
            "21.3",
        ],
        "package": {
            "filename": (
                f"CoreELEC-{target}-21.3-"
                f"Omega_devel_{BUILD}.tar"
            ),
            "sha256": "b" * 64,
            "size_bytes": 256624640,
            "kernel_bytes": 15757312,
            "system_bytes": 233541632,
            "extracted_bytes": 256000000,
        },
    }


def encode(data):

    return json.dumps(data).encode("utf-8")


class FirmwareManifestTests(unittest.TestCase):

    def parse(self, data=None, target=NG):

        if data is None:
            data = fixture(target)

        return manifest.parse_manifest(
            encode(data), target
        )

    def assert_rejected(self, data):

        with self.assertRaises(
            manifest.FirmwareManifestError
        ):
            self.parse(data)

    def test_valid_ng(self):

        result = self.parse()

        self.assertEqual(result.target, NG)
        self.assertEqual(result.kodi_generation, 21)
        self.assertEqual(result.build, BUILD)

    def test_valid_ne(self):

        result = self.parse(target=NE)

        self.assertEqual(result.target, NE)
        self.assertEqual(
            result.architecture, "aarch64"
        )

    def test_cross_platform_rejected(self):

        self.assert_rejected(fixture(NE))

    def test_missing_fields(self):

        for field in manifest.ROOT_FIELDS:

            with self.subTest(field=field):

                data = fixture()
                del data[field]

                self.assert_rejected(data)

    def test_unknown_root_field(self):

        data = fixture()
        data["download_url"] = "https://example.com"

        self.assert_rejected(data)

    def test_unknown_package_field(self):

        data = fixture()
        data["package"]["path"] = "../update"

        self.assert_rejected(data)

    def test_invalid_root_values(self):

        cases = {
            "schema": [True, 0, 2, "1"],
            "distribution": ["CoreELEC", "", None],
            "kodi_generation": [22, True, "21"],
            "enabled": [0, 1, "true", None],
            "target": [NE, [], None],
            "device": ["Amlogic-ne", ""],
            "architecture": ["aarch64", None],
            "release_sequence": [
                0, -1, True, 1.5, 2**63
            ],
            "version": ["21.03", "22.0", "bad"],
            "build": [
                "20260230120000", "bad", None
            ],
            "build_id": [
                "a" * 39, "A" * 40, None
            ],
            "minimum_addon_version": [
                "2.3", "bad", True
            ],
        }

        for field, values in cases.items():

            for value in values:

                with self.subTest(
                    field=field, value=value
                ):
                    data = fixture()
                    data[field] = value

                    self.assert_rejected(data)

    def test_source_versions(self):

        for sources in (
            [],
            None,
            "21.2.5",
            ["bad"],
            ["22.0"],
            ["21.3", "21.3.0"],
            ["21.2.5"] * 33,
        ):
            with self.subTest(sources=sources):

                data = fixture()
                data["source_versions"] = sources

                self.assert_rejected(data)

    def test_invalid_filename(self):

        original = fixture()["package"]["filename"]

        for filename in (
            "../" + original,
            "/tmp/" + original,
            original + ".gz",
            original + ".zip",
            original.replace(NG, NE),
            original.replace(BUILD, "20261203120000"),
            original.replace("21.3", "21.2.5"),
            original + "\n",
            None,
        ):
            with self.subTest(filename=filename):

                data = fixture()
                data["package"]["filename"] = filename

                self.assert_rejected(data)

    def test_invalid_sha256(self):

        for digest in (
            "", None, "a" * 63,
            "A" * 64, "g" * 64,
        ):
            data = fixture()
            data["package"]["sha256"] = digest

            self.assert_rejected(data)

    def test_invalid_sizes(self):

        for field in (
            "size_bytes",
            "kernel_bytes",
            "system_bytes",
            "extracted_bytes",
        ):
            for value in (0, -1, True, 1.5, 2**40):

                with self.subTest(
                    field=field, value=value
                ):
                    data = fixture()
                    data["package"][field] = value

                    self.assert_rejected(data)

    def test_inconsistent_sizes(self):

        data = fixture()
        data["package"]["extracted_bytes"] = 1

        self.assert_rejected(data)

        data = fixture()
        data["package"]["extracted_bytes"] = (
            data["package"]["size_bytes"]
        )

        self.assert_rejected(data)

    def test_duplicate_root_field(self):

        raw = encode(fixture())

        raw = b'{"schema":1,' + raw[1:]

        with self.assertRaisesRegex(
            manifest.FirmwareManifestError,
            "^DUPLICATE_JSON_FIELD$",
        ):
            manifest.parse_manifest(raw, NG)

    def test_duplicate_nested_field(self):

        raw = encode(fixture()).replace(
            b'"package": {',
            b'"package": {"size_bytes":1,',
        )

        with self.assertRaisesRegex(
            manifest.FirmwareManifestError,
            "^DUPLICATE_JSON_FIELD$",
        ):
            manifest.parse_manifest(raw, NG)

    def test_invalid_json(self):

        for raw in (
            b"",
            b"\xff",
            b"{",
            b"[]",
            b"null",
            b'{"value":NaN}',
            b'{"value":Infinity}',
            b" " * 16385,
            b"[" * 2000 + b"]" * 2000,
        ):
            with self.assertRaises(
                manifest.FirmwareManifestError
            ):
                manifest.parse_manifest(raw, NG)

    def test_release_disabled(self):

        data = fixture()
        data["enabled"] = False

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(data),
                version.FirmwareIdentity("21.2.5"),
                "2.3.11",
            ),
            "RELEASE_DISABLED",
        )

    def test_director_update_required(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity("21.2.5"),
                "2.3.10",
            ),
            "DIRECTOR_UPDATE_REQUIRED",
        )

    def test_source_not_authorized(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity("21.1"),
                "2.3.11",
            ),
            "UNSUPPORTED_SOURCE_VERSION",
        )

    def test_valid_candidate(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity("21.2.5"),
                "2.3.11",
            ),
            "UPDATE_AVAILABLE",
        )

    def test_same_build(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity(
                    "21.3", BUILD
                ),
                "2.3.11",
            ),
            "UP_TO_DATE",
        )

    def test_same_version_newer_build(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity(
                    "21.3", "20261201120000"
                ),
                "2.3.11",
            ),
            "UPDATE_AVAILABLE",
        )

    def test_downgrade_blocked(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity(
                    "21.3", "20261203120000"
                ),
                "2.3.11",
            ),
            "LOCAL_NEWER",
        )

    def test_unknown_build_blocked(self):

        self.assertEqual(
            manifest.evaluate_release(
                self.parse(),
                version.FirmwareIdentity("21.3"),
                "2.3.11",
            ),
            "LOCAL_BUILD_UNKNOWN",
        )


if __name__ == "__main__":
    unittest.main()
