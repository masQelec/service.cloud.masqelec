# -*- coding: utf-8 -*-

import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import rclone_two_mount_standalone_role as role


class StandaloneRoleTests(unittest.TestCase):

    def test_actual_addon_root(self):

        self.assertEqual(
            role.ADDON,
            Path(__file__).resolve().parents[1] / "service.cloud.masqelec",
        )

        values = role._literal_master_identity()

        self.assertEqual(len(values), 2)

        self.assertTrue(
            all(isinstance(value, str) for value in values)
        )

    def test_identity_read_without_kodi(self):

        with tempfile.TemporaryDirectory() as temporary:

            root = Path(temporary)

            (root / "lib").mkdir()

            path = root / "lib/device_utils.py"

            path.write_text(
                'DEFAULT_MASTER_ETH0_MACS = "001122334455"\n'
                'DEFAULT_MASTER_NODE_NAME_ZEROTIER = "TEST-MASTER"\n'
            )

            with patch.object(role, "ADDON", root):

                self.assertEqual(
                    role._literal_master_identity(),
                    ("001122334455", "TEST-MASTER"),
                )

    def test_incomplete_identity_rejected(self):

        with tempfile.TemporaryDirectory() as temporary:

            root = Path(temporary)
            (root / "lib").mkdir()

            (root / "lib/device_utils.py").write_text(
                'DEFAULT_MASTER_ETH0_MACS = "001122334455"\n'
            )

            with patch.object(role, "ADDON", root):

                with self.assertRaises(ValueError):

                    role._literal_master_identity()

    def test_client_role(self):

        with patch.object(
            role,
            "_literal_master_identity",
            return_value=("001122334455", "MASTER"),
        ), patch.object(
            role.Path,
            "read_text",
            return_value="aa:bb:cc:dd:ee:ff",
        ):

            self.assertEqual(
                role._read_role_standalone(),
                "CLIENT",
            )

    def test_invalid_mac(self):

        with patch.object(
            role,
            "_literal_master_identity",
            return_value=("001122334455", "MASTER"),
        ), patch.object(
            role.Path,
            "read_text",
            return_value="invalid",
        ):

            self.assertEqual(
                role._read_role_standalone(),
                "UNKNOWN",
            )

    def test_matching_master(self):

        with tempfile.TemporaryDirectory() as temporary:

            config = Path(temporary) / "network.conf"
            config.write_text("n=MASTER\nC=ignored\n")

            with patch.object(
                role,
                "_literal_master_identity",
                return_value=("001122334455", "MASTER"),
            ), patch.object(
                role.Path,
                "read_text",
                return_value="00:11:22:33:44:55",
            ), patch.object(
                role.os.path,
                "isdir",
                return_value=True,
            ), patch.object(
                role.glob,
                "glob",
                return_value=[str(config)],
            ):

                self.assertEqual(
                    role._read_role_standalone(),
                    "MASTER",
                )


if __name__ == "__main__":
    unittest.main()
