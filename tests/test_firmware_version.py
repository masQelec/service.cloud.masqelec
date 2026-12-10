# -*- coding: utf-8 -*-

import sys
import unittest

from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "service.cloud.masqelec")
)

from lib import firmware_version as version


Identity = version.FirmwareIdentity

NG_BUILD = "20261202173411"
NE_BUILD = "20261202175334"
OLDER_BUILD = "20251227145339"


class FirmwareVersionTests(unittest.TestCase):

    def test_normalization(self):

        self.assertEqual(
            version.parse_version("21.3"),
            (21, 3, 0),
        )

        self.assertEqual(
            version.parse_version("21.3"),
            version.parse_version("21.3.0"),
        )

    def test_numeric_comparison(self):

        self.assertGreater(
            version.parse_version("21.10"),
            version.parse_version("21.9"),
        )

    def test_invalid_versions(self):

        for value in (
            None, True, 21, "", "21",
            "21.03", "021.3", "21.3.0.0",
            "21.3-beta", "21.3\n",
            "21.3x", "21.-3", "２１.3",
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    version.FirmwareVersionError
                ):
                    version.parse_version(value)

    def test_invalid_builds(self):

        for value in (
            None, True, 20261202173411, "",
            "20261302173411",
            "20260230173411",
            "20261202253411",
            "20261202173460",
            "2026120217341",
            "20261202173411x",
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    version.FirmwareVersionError
                ):
                    version.parse_build(value)

    def test_ng_metadata(self):

        result = version.identity_from_os_release(
            "21.3",
            "21.3-Omega_devel_" + NG_BUILD,
        )

        self.assertEqual(
            result, Identity("21.3", NG_BUILD)
        )

    def test_ne_metadata(self):

        result = version.identity_from_os_release(
            "21.3",
            "21.3-Omega_devel_" + NE_BUILD,
        )

        self.assertEqual(
            result, Identity("21.3", NE_BUILD)
        )

    def test_metadata_mismatch(self):

        with self.assertRaisesRegex(
            version.FirmwareVersionError,
            "^OS_RELEASE_VERSION_MISMATCH$",
        ):
            version.identity_from_os_release(
                "21.2.5",
                "21.3-Omega_devel_" + NG_BUILD,
            )

    def test_legacy_to_ng(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.2.5", OLDER_BUILD),
                Identity("21.3", NG_BUILD),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_legacy_to_ne(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.2.5", OLDER_BUILD),
                Identity("21.3", NE_BUILD),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_same_version_new_build(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.3", NG_BUILD),
                Identity("21.3", "20261203120000"),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_same_build(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.3", NG_BUILD),
                Identity("21.3.0", NG_BUILD),
            ),
            version.UP_TO_DATE,
        )

    def test_converges_to_older_version(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.3", NG_BUILD),
                Identity("21.2.5", OLDER_BUILD),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_converges_to_older_build(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.3", NG_BUILD),
                Identity("21.3", "20261201120000"),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_unknown_local_build(self):

        local = version.identity_from_os_release(
            "21.3", "21.3-Omega"
        )

        self.assertEqual(
            version.decide_update(
                local,
                Identity("21.3", NG_BUILD),
            ),
            version.LOCAL_BUILD_UNKNOWN,
        )

    def test_unknown_build_higher_version(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.2.5"),
                Identity("21.3", NG_BUILD),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_remote_build_required(self):

        with self.assertRaisesRegex(
            version.FirmwareVersionError,
            "^REMOTE_BUILD_REQUIRED$",
        ):
            version.decide_update(
                Identity("21.2.5"),
                Identity("21.3"),
            )

    def test_future_generation_upgrade(self):

        self.assertEqual(
            version.decide_update(
                Identity("21.3", NG_BUILD),
                Identity("22.0", "20270101120000"),
            ),
            version.UPDATE_AVAILABLE,
        )

    def test_addon_minimum(self):

        self.assertTrue(
            version.addon_version_allowed(
                "2.3.10", "2.3.9"
            )
        )

        self.assertFalse(
            version.addon_version_allowed(
                "2.3.10", "2.3.11"
            )
        )

        self.assertTrue(
            version.addon_version_allowed(
                "2.3.10", "2.3.10.0"
            )
        )

    def test_invalid_addon_version(self):

        for value in (
            None, True, "2.3", "2.3.10-beta",
            "2.3.010", "2.3.10.0.1",
        ):
            with self.subTest(value=value):
                with self.assertRaises(
                    version.FirmwareVersionError
                ):
                    version.addon_version_allowed(
                        value, "2.3.10"
                    )


if __name__ == "__main__":
    unittest.main()
