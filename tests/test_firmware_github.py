import json
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from dataclasses import replace
from unittest.mock import patch

from lib import firmware_github as github
from lib import firmware_policy as policy
from lib import firmware_transport as transport
from lib import firmware_trust as trust
from lib import firmware_bootstrap as bootstrap


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class GitHubFirmwareTests(unittest.TestCase):

    def setUp(self):

        self.public = trust.load_trusted_public_key()

        self.initial = bootstrap.load_bootstrap(
            NG, self.public
        )

    def test_ng_publication_url(self):

        self.assertEqual(
            github.publication_url(NG),
            "https://raw.githubusercontent.com/"
            "masQelec/cloud.masqelec/21/"
            "firmware/21/Amlogic-ng.arm/"
            "publication.json",
        )

    def test_ne_publication_url(self):

        self.assertEqual(
            github.publication_url(NE),
            "https://raw.githubusercontent.com/"
            "masQelec/cloud.masqelec/21/"
            "firmware/21/Amlogic-ne.aarch64/"
            "publication.json",
        )

    def test_ng_release_tag(self):

        self.assertEqual(
            github.release_tag(
                self.initial.publication
            ),
            "firmware-21-ng-000001",
        )

    def test_ne_release_tag(self):

        initial = bootstrap.load_bootstrap(
            NE, self.public
        )

        self.assertEqual(
            github.release_tag(
                initial.publication
            ),
            "firmware-21-ne-000001",
        )

    def test_exact_package_url(self):

        publication = replace(
            self.initial.publication,
            enabled=True,
            release_sequence=2,
        )

        self.assertEqual(
            github.package_url(publication),
            "https://github.com/masQelec/"
            "cloud.masqelec/releases/download/"
            "firmware-21-ng-000002/"
            + publication.package.filename,
        )

    def test_disabled_package_rejected(self):

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.package_url(
                self.initial.publication
            )

    def test_wrong_generation_rejected(self):

        publication = replace(
            self.initial.publication,
            kodi_generation=22,
        )

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.release_tag(publication)

    def test_atomic_publication_roundtrip(self):

        raw = github.encode_publication(
            self.initial.raw_manifest,
            self.initial.raw_signature,
        )

        manifest, signature = (
            github.decode_publication(raw)
        )

        self.assertEqual(
            manifest, self.initial.raw_manifest
        )

        self.assertEqual(
            signature, self.initial.raw_signature
        )

    def test_authentication_survives_encoding(self):

        raw = github.encode_publication(
            self.initial.raw_manifest,
            self.initial.raw_signature,
        )

        manifest, signed = (
            github.decode_publication(raw)
        )

        result = transport.manifest.authenticate_manifest(
            manifest,
            signed,
            self.public,
            NG,
        )

        self.assertEqual(
            result,
            self.initial.publication,
        )

    def test_duplicate_fields_rejected(self):

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.decode_publication(
                b'{"schema":1,"schema":1}'
            )

    def test_invalid_base64_rejected(self):

        raw = json.dumps({
            "schema": 1,
            "manifest": "!!!",
            "signature": "!!!",
        }).encode()

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.decode_publication(raw)

    def test_unknown_fields_rejected(self):

        raw = json.dumps({
            "schema": 1,
            "manifest": "AA==",
            "signature": "AA==",
            "url": "https://example.com/",
        }).encode()

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.decode_publication(raw)

    def test_oversized_publication_rejected(self):

        with self.assertRaises(
            github.FirmwareGitHubError
        ):

            github.decode_publication(
                b"x" * (
                    github.MAX_PUBLICATION_BYTES + 1
                )
            )

    def test_untrusted_sources_rejected(self):

        for source in (
            "http://github.com/",
            "file:///etc/passwd",
            "https://example.com/firmware.tar",
            github.publication_url(NG) + "?other=1",
            github.publication_url(NG) + "/../test",
        ):

            with self.subTest(source=source):

                self.assertFalse(
                    github.valid_source(source)
                )

    def test_valid_sources(self):

        self.assertTrue(
            github.valid_source(
                github.publication_url(NG)
            )
        )

        publication = replace(
            self.initial.publication,
            enabled=True,
            release_sequence=2,
        )

        self.assertTrue(
            github.valid_source(
                github.package_url(publication)
            )
        )

    def test_production_disabled(self):

        with self.assertRaisesRegex(
            transport.FirmwareTransportError,
            "FIRMWARE_RUNTIME_DISABLED",
        ):

            transport.GitHubTransport()

    def test_legacy_production_disabled(self):

        with patch.object(
            policy, "RUNTIME_ENABLED", True
        ):

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "LEGACY_RCLONE_PRODUCTION_DISABLED",
            ):

                transport.RcloneTransport()

    def test_metadata_no_redirects(self):

        from lib import firmware_https_download as https

        provider = transport.GitHubTransport(
            laboratory=True,
        )

        command = provider.transfer_command(
            github.publication_url(NG),
            "/tmp/firmware-test",
            4096,
        )

        self.assertEqual(command[1], "-I")
        self.assertEqual(command[-1], "4096")

        self.assertEqual(
            https.source_kind(command[-3]),
            "metadata",
        )

    def test_asset_https_redirects(self):

        from lib import firmware_https_download as https

        provider = transport.GitHubTransport(
            laboratory=True,
        )

        publication = replace(
            self.initial.publication,
            enabled=True,
        )

        command = provider.transfer_command(
            github.package_url(publication),
            "/tmp/firmware-test",
            4096,
        )

        self.assertEqual(
            https.source_kind(command[-3]),
            "package",
        )

    def test_untrusted_command_rejected(self):

        provider = transport.GitHubTransport(
            laboratory=True,
        )

        with self.assertRaisesRegex(
            transport.FirmwareTransportError,
            "UNAUTHORIZED_GITHUB_SOURCE",
        ):

            provider.transfer_command(
                "https://example.com/payload.tar",
                "/tmp/firmware-test",
                4096,
            )


if __name__ == "__main__":
    unittest.main()
