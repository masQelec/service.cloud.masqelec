# -*- coding: utf-8 -*-

import unittest

from unittest.mock import patch

from lib import firmware_policy as policy


class FirmwareRuntimePolicyTests(unittest.TestCase):

    def test_packaged_production_enabled(self):

        self.assertTrue(
            policy.production_enabled()
        )

    @patch.object(policy, "RUNTIME_ENABLED", False)
    def test_laboratory_enabled(self):

        self.assertTrue(
            policy.execution_mode_allowed(True)
        )

    @patch.object(policy, "RUNTIME_ENABLED", False)
    def test_production_mode_blocked(self):

        self.assertFalse(
            policy.execution_mode_allowed(False)
        )

    def test_production_mode_enabled_explicitly(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            self.assertTrue(
                policy.execution_mode_allowed(False)
            )

            self.assertFalse(
                policy.execution_mode_allowed(True)
            )

    def test_invalid_mode_rejected(self):

        for value in (None, 0, 1, "true", []):

            with self.subTest(value=value):

                self.assertFalse(
                    policy.execution_mode_allowed(
                        value
                    )
                )

    def test_invalid_runtime_flag_rejected(self):

        for value in (None, 0, 1, "true"):

            with patch.object(
                policy,
                "RUNTIME_ENABLED",
                value,
            ):

                self.assertFalse(
                    policy.execution_mode_allowed(
                        True
                    )
                )

                self.assertFalse(
                    policy.execution_mode_allowed(
                        False
                    )
                )


if __name__ == "__main__":
    unittest.main()
