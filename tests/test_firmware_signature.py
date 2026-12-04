# -*- coding: utf-8 -*-

import subprocess
import tempfile
import unittest

from pathlib import Path

from lib import firmware_manifest as manifest
from lib import firmware_signature as signature

from test_firmware_manifest import fixture, encode, NG


class FirmwareSignatureTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        cls.temp = tempfile.TemporaryDirectory(
            prefix="masqelec-fw-test-"
        )

        cls.addClassCleanup(cls.temp.cleanup)

        cls.root = Path(cls.temp.name)

        cls.private = cls.root / "private.pem"
        cls.public = cls.root / "public.pem"

        cls.openssl(
            "genpkey",
            "-algorithm", "ED25519",
            "-out", str(cls.private),
        )

        cls.openssl(
            "pkey",
            "-in", str(cls.private),
            "-pubout",
            "-out", str(cls.public),
        )

        cls.public_bytes = cls.public.read_bytes()

        cls.other_private = cls.root / "other.pem"
        cls.other_public = cls.root / "other-public.pem"

        cls.openssl(
            "genpkey",
            "-algorithm", "ED25519",
            "-out", str(cls.other_private),
        )

        cls.openssl(
            "pkey",
            "-in", str(cls.other_private),
            "-pubout",
            "-out", str(cls.other_public),
        )

        cls.rsa_private = cls.root / "rsa.pem"
        cls.rsa_public = cls.root / "rsa-public.pem"

        cls.openssl(
            "genpkey",
            "-algorithm", "RSA",
            "-pkeyopt", "rsa_keygen_bits:2048",
            "-out", str(cls.rsa_private),
        )

        cls.openssl(
            "pkey",
            "-in", str(cls.rsa_private),
            "-pubout",
            "-out", str(cls.rsa_public),
        )

    @staticmethod
    def openssl(*arguments):

        subprocess.run(
            ["/usr/bin/openssl", *arguments],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=30,
        )

    def sign(self, raw):

        data = self.root / "data.json"
        signed = self.root / "data.sig"

        data.write_bytes(raw)

        self.openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(self.private),
            "-rawin",
            "-in", str(data),
            "-out", str(signed),
        )

        return signed.read_bytes()

    def test_valid_signature(self):

        raw = encode(fixture())

        self.assertTrue(
            signature.verify_signature(
                raw,
                self.sign(raw),
                self.public_bytes,
            )
        )

    def test_altered_manifest(self):

        raw = encode(fixture())
        signed = self.sign(raw)

        data = fixture()
        data["enabled"] = False

        with self.assertRaisesRegex(
            signature.FirmwareSignatureError,
            "^SIGNATURE_VERIFICATION_FAILED$",
        ):
            signature.verify_signature(
                encode(data),
                signed,
                self.public_bytes,
            )

    def test_wrong_public_key(self):

        raw = encode(fixture())

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):
            signature.verify_signature(
                raw,
                self.sign(raw),
                self.other_public.read_bytes(),
            )

    def test_wrong_key_algorithm(self):

        raw = encode(fixture())

        with self.assertRaisesRegex(
            signature.FirmwareSignatureError,
            "^INVALID_ED25519_PUBLIC_KEY$",
        ):
            signature.verify_signature(
                raw,
                self.sign(raw),
                self.rsa_public.read_bytes(),
            )

    def test_modified_signature(self):

        raw = encode(fixture())
        signed = bytearray(self.sign(raw))
        signed[0] ^= 1

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):
            signature.verify_signature(
                raw,
                bytes(signed),
                self.public_bytes,
            )

    def test_invalid_signature_size(self):

        for value in (
            b"", b"a" * 63, b"a" * 65, None
        ):
            with self.assertRaisesRegex(
                signature.FirmwareSignatureError,
                "^INVALID_SIGNATURE_SIZE$",
            ):
                signature.verify_signature(
                    b"{}",
                    value,
                    self.public_bytes,
                )

    def test_invalid_manifest_size(self):

        for raw in (b"", b"x" * 16385, None):

            with self.assertRaisesRegex(
                signature.FirmwareSignatureError,
                "^INVALID_MANIFEST_SIZE$",
            ):
                signature.verify_signature(
                    raw,
                    b"x" * 64,
                    self.public_bytes,
                )

    def test_invalid_public_key(self):

        for key in (b"", b"x" * 4097, None):

            with self.assertRaisesRegex(
                signature.FirmwareSignatureError,
                "^INVALID_PUBLIC_KEY$",
            ):
                signature.verify_signature(
                    b"{}",
                    b"x" * 64,
                    key,
                )

    def test_malformed_public_key(self):

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):
            signature.verify_signature(
                b"{}",
                b"x" * 64,
                b"not a public key",
            )

    def test_openssl_unavailable(self):

        raw = encode(fixture())

        with self.assertRaisesRegex(
            signature.FirmwareSignatureError,
            "^OPENSSL_UNAVAILABLE$",
        ):
            signature.verify_signature(
                raw,
                self.sign(raw),
                self.public_bytes,
                openssl="/nonexistent/openssl",
            )

    def test_authenticated_manifest(self):

        raw = encode(fixture())

        result = manifest.authenticate_manifest(
            raw,
            self.sign(raw),
            self.public_bytes,
            NG,
        )

        self.assertEqual(result.target, NG)
        self.assertTrue(result.enabled)

    def test_signed_invalid_manifest(self):

        data = fixture()
        data["kodi_generation"] = 22

        raw = encode(data)

        with self.assertRaisesRegex(
            manifest.FirmwareManifestError,
            "^WRONG_FIRMWARE_GENERATION$",
        ):
            manifest.authenticate_manifest(
                raw,
                self.sign(raw),
                self.public_bytes,
                NG,
            )

    def test_authentication_before_json_parsing(self):

        raw = b"not valid JSON"

        with self.assertRaisesRegex(
            signature.FirmwareSignatureError,
            "^SIGNATURE_VERIFICATION_FAILED$",
        ):
            manifest.authenticate_manifest(
                raw,
                b"x" * 64,
                self.public_bytes,
                NG,
            )


if __name__ == "__main__":
    unittest.main()
