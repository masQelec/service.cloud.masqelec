# -*- coding: utf-8 -*-

import hashlib
import subprocess
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import firmware_trust as trust


class FirmwareTrustTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        temporary = tempfile.TemporaryDirectory()

        cls.addClassCleanup(temporary.cleanup)

        cls.base = Path(temporary.name)

        cls.private = cls.base / "private.pem"
        cls.public = cls.base / "public.pem"

        subprocess.run(
            [
                "/usr/bin/openssl",
                "genpkey",
                "-algorithm", "ED25519",
                "-out", str(cls.private),
            ],
            check=True,
            capture_output=True,
        )

        cls.private.chmod(0o600)

        subprocess.run(
            [
                "/usr/bin/openssl",
                "pkey",
                "-in", str(cls.private),
                "-pubout",
                "-out", str(cls.public),
            ],
            check=True,
            capture_output=True,
        )

        cls.public.chmod(0o600)

        cls.raw = cls.public.read_bytes()

        der = subprocess.run(
            [
                "/usr/bin/openssl",
                "pkey",
                "-pubin",
                "-in", str(cls.public),
                "-outform", "DER",
            ],
            check=True,
            capture_output=True,
        ).stdout

        cls.fingerprint = hashlib.sha256(
            der
        ).hexdigest()

    def test_valid_public_key(self):

        self.assertEqual(
            trust.load_key(
                self.public,
                self.fingerprint,
            ),
            self.raw,
        )

    def test_fingerprint_mismatch(self):

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "PUBLIC_KEY_FINGERPRINT_MISMATCH",
        ):

            trust.load_key(
                self.public,
                "0" * 64,
            )

    def test_missing_fingerprint(self):

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "TRUST_FINGERPRINT_NOT_CONFIGURED",
        ):

            trust.load_key(
                self.public,
                None,
            )

    def test_missing_public_key(self):

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "PUBLIC_KEY_UNAVAILABLE",
        ):

            trust.load_key(
                self.base / "missing.pem",
                self.fingerprint,
            )

    def test_private_key_not_accepted(self):

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "INVALID_PUBLIC_KEY_PEM",
        ):

            trust.load_key(
                self.private,
                self.fingerprint,
            )

    def test_symlink_rejected(self):

        path = self.base / "linked.pem"

        path.symlink_to(self.public)

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "UNSAFE_PUBLIC_KEY_PATH",
        ):

            trust.load_key(
                path,
                self.fingerprint,
            )

    def test_writable_key_rejected(self):

        path = self.base / "writable.pem"

        path.write_bytes(self.raw)

        path.chmod(0o666)

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "PUBLIC_KEY_WRITABLE_BY_OTHERS",
        ):

            trust.load_key(
                path,
                self.fingerprint,
            )

    def test_hardlinked_key_rejected(self):

        import os

        path = self.base / "hardlink.pem"

        os.link(self.public, path)

        try:

            with self.assertRaisesRegex(
                trust.FirmwareTrustError,
                "INVALID_PUBLIC_KEY_FILE",
            ):

                trust.load_key(
                    path,
                    self.fingerprint,
                )

        finally:

            path.unlink()

    def test_non_ed25519_key_rejected(self):

        private = self.base / "rsa-private.pem"
        public = self.base / "rsa-public.pem"

        subprocess.run(
            [
                "/usr/bin/openssl",
                "genpkey",
                "-algorithm", "RSA",
                "-pkeyopt", "rsa_keygen_bits:2048",
                "-out", str(private),
            ],
            check=True,
            capture_output=True,
        )

        private.chmod(0o600)

        subprocess.run(
            [
                "/usr/bin/openssl",
                "pkey",
                "-in", str(private),
                "-pubout",
                "-out", str(public),
            ],
            check=True,
            capture_output=True,
        )

        public.chmod(0o600)

        with self.assertRaisesRegex(
            trust.FirmwareTrustError,
            "INVALID_ED25519_PUBLIC_KEY",
        ):

            trust.load_key(
                public,
                self.fingerprint,
            )

    def test_default_trust_not_configured(self):
        from unittest.mock import patch

        with patch.object(
            trust,
            "TRUSTED_KEY_SHA256",
            None,
        ):
            with self.assertRaisesRegex(
                trust.FirmwareTrustError,
                "TRUST_FINGERPRINT_NOT_CONFIGURED",
            ):
                trust.load_trusted_public_key()

    def test_definitive_distributed_public_key(self):
        expected = (
            "abf603525644caae17825c812368dcbad"
            "61ab7490c8f61f75997d20f4d3ffb95"
        )

        self.assertEqual(
            trust.TRUSTED_KEY_SHA256,
            expected,
        )

        public = trust.load_trusted_public_key()

        self.assertEqual(
            trust.public_key_fingerprint(public),
            expected,
        )

    def test_fixed_director_key(self):

        with patch.object(
            trust,
            "TRUST_DIRECTORY",
            self.base,
        ), patch.object(
            trust,
            "TRUSTED_KEY_SHA256",
            self.fingerprint,
        ):

            self.assertEqual(
                trust.load_trusted_public_key(),
                self.raw,
            )


if __name__ == "__main__":
    unittest.main()
