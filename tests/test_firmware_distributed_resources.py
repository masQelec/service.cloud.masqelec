"""Verificacion de los recursos reales distribuidos con Cloud."""

import hashlib
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import firmware_bootstrap as bootstrap
from lib import firmware_manifest as manifest
from lib import firmware_policy as policy
from lib import firmware_signature as signature
from lib import firmware_trust as trust


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"

EXPECTED = {
    NG: (
        "7df662ecf412220340b2421b23ba2c526"
        "27b7c0b9b51b3790c38e1dd813ebbf7"
    ),
    NE: (
        "098dcc50ef3e484fcfc8cfa635080ea09"
        "dfafad006cf159beb17152d5fda0918"
    ),
}


class DistributedFirmwareResourcesTests(
    unittest.TestCase
):

    def setUp(self):

        self.public = (
            trust.load_trusted_public_key()
        )

    def check_target(self, target):

        authenticated = bootstrap.load_bootstrap(
            target,
            self.public,
        )

        publication = authenticated.publication

        self.assertEqual(
            publication.target, target
        )

        self.assertEqual(
            publication.release_sequence, 1
        )

        self.assertFalse(publication.enabled)

        self.assertEqual(
            hashlib.sha256(
                authenticated.raw_manifest
            ).hexdigest(),
            EXPECTED[target],
        )

        self.assertEqual(
            bootstrap.BOOTSTRAP_SHA256[target],
            EXPECTED[target],
        )

        return authenticated

    def test_distributed_ng_bootstrap(self):

        self.check_target(NG)

    def test_distributed_ne_bootstrap(self):

        self.check_target(NE)

    def test_complete_platform_pin_set(self):

        self.assertEqual(
            bootstrap.BOOTSTRAP_SHA256,
            EXPECTED,
        )

        self.assertEqual(
            set(EXPECTED),
            set(policy.SUPPORTED_TARGETS),
        )

    def test_modified_manifest_rejected(self):

        authenticated = self.check_target(NG)

        with tempfile.TemporaryDirectory() as tmp:

            root = Path(tmp)
            folder = root / NG
            folder.mkdir(mode=0o700)

            path = folder / "manifest.json"
            path.write_bytes(
                authenticated.raw_manifest + b" "
            )

            signed = folder / "manifest.sig"
            signed.write_bytes(
                authenticated.raw_signature
            )

            path.chmod(0o600)
            signed.chmod(0o600)

            with patch.object(
                bootstrap,
                "BOOTSTRAP_DIRECTORY",
                root,
            ):

                with self.assertRaises(
                    bootstrap.FirmwareBootstrapError
                ):

                    bootstrap.load_bootstrap(
                        NG, self.public
                    )

    def test_modified_signature_rejected(self):

        authenticated = self.check_target(NG)

        signed = bytearray(
            authenticated.raw_signature
        )

        signed[0] ^= 1

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):

            manifest.authenticate_manifest(
                authenticated.raw_manifest,
                bytes(signed),
                self.public,
                NG,
            )

    def test_authentic_wrong_platform_rejected(self):

        authenticated = self.check_target(NE)

        with self.assertRaises(
            manifest.FirmwareManifestError
        ):

            manifest.authenticate_manifest(
                authenticated.raw_manifest,
                authenticated.raw_signature,
                self.public,
                NG,
            )

    def test_only_public_resources_distributed(self):

        root = trust.TRUST_DIRECTORY

        expected = {
            "public.pem",
            "bootstrap/" + NG + "/manifest.json",
            "bootstrap/" + NG + "/manifest.sig",
            "bootstrap/" + NE + "/manifest.json",
            "bootstrap/" + NE + "/manifest.sig",
        }

        observed = set()

        for path in root.rglob("*"):

            self.assertFalse(path.is_symlink())

            if path.is_file():

                observed.add(
                    str(path.relative_to(root))
                )

                self.assertNotIn(
                    b"PRIVATE KEY",
                    path.read_bytes(),
                )

        self.assertEqual(observed, expected)


if __name__ == "__main__":

    unittest.main()
