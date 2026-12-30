import io
import os
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import urllib.request

from dataclasses import replace
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch

from lib import firmware_https_download as https
from lib import firmware_github as github
from lib import firmware_transport as transport
from lib import firmware_trust as trust
from lib import firmware_bootstrap as bootstrap


NG = "Amlogic-ng.arm"


class FakeResponse(io.BytesIO):

    status = 200

    def __init__(
        self, raw,
        length=None,
        encoding=None,
    ):

        super().__init__(raw)

        self.headers = Message()

        if length is not None:

            self.headers["Content-Length"] = str(
                length
            )

        if encoding is not None:

            self.headers["Content-Encoding"] = (
                encoding
            )


class FirmwareHTTPSTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.path = self.root / "download.bin"

        self.public = trust.load_trusted_public_key()

        initial = bootstrap.load_bootstrap(
            NG, self.public
        )

        publication = replace(
            initial.publication,
            enabled=True,
            release_sequence=2,
        )

        self.url = github.package_url(
            publication
        )

    def redirect(self, handler, url):

        return handler.redirect_request(
            urllib.request.Request(self.url),
            None,
            302,
            "Found",
            Message(),
            url,
        )

    def test_valid_metadata_source(self):

        self.assertEqual(
            https.source_kind(
                github.publication_url(NG)
            ),
            "metadata",
        )

    def test_valid_package_source(self):

        self.assertEqual(
            https.source_kind(self.url),
            "package",
        )

    def test_metadata_redirect_denied(self):

        handler = https.RestrictedRedirects(
            "metadata"
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "METADATA_REDIRECT_DENIED",
        ):

            self.redirect(
                handler,
                "https://release-assets.githubusercontent.com/a",
            )

    def test_asset_redirect_allowed(self):

        handler = https.RestrictedRedirects(
            "package"
        )

        redirected = self.redirect(
            handler,
            "https://release-assets.githubusercontent.com/a?test=1",
        )

        self.assertEqual(
            redirected.get_method(), "GET"
        )

    def test_legacy_asset_host_allowed(self):

        handler = https.RestrictedRedirects(
            "package"
        )

        self.redirect(
            handler,
            "https://objects.githubusercontent.com/a",
        )

    def test_untrusted_redirects_rejected(self):

        for url in (
            "https://example.com/a",
            "http://objects.githubusercontent.com/a",
            "https://objects.githubusercontent.com.example.com/a",
            "https://user@objects.githubusercontent.com/a",
            "https://objects.githubusercontent.com:8443/a",
            "https://127.0.0.1/a",
            "file:///etc/passwd",
        ):

            with self.subTest(url=url):

                with self.assertRaises(
                    https.DownloadError
                ):

                    self.redirect(
                        https.RestrictedRedirects(
                            "package"
                        ),
                        url,
                    )

    def test_redirect_limit(self):

        handler = https.RestrictedRedirects(
            "package"
        )

        for _ in range(3):

            self.redirect(
                handler,
                "https://objects.githubusercontent.com/a",
            )

        with self.assertRaisesRegex(
            https.DownloadError,
            "REDIRECT_LIMIT_EXCEEDED",
        ):

            self.redirect(
                handler,
                "https://objects.githubusercontent.com/b",
            )

    def test_redirect_closes_without_reading(self):
        handler = https.RestrictedRedirects("package")
        handler.parent = Mock()
        req = urllib.request.Request(self.url)
        req.timeout = 9
        response = Mock()
        response.read.side_effect = AssertionError("unbounded read")
        headers = Message()
        headers["Location"] = "https://objects.githubusercontent.com/a"
        result = handler.http_error_307(req, response, 307, "Redirect", headers)
        response.read.assert_not_called()
        response.close.assert_called_once()
        redirected = handler.parent.open.call_args.args[0]
        self.assertEqual(redirected.full_url, headers["Location"])
        self.assertEqual(handler.parent.open.call_args.kwargs["timeout"], 9)
        self.assertIs(result, handler.parent.open.return_value)

    def test_redirect_rejects_duplicate_location_and_closes(self):
        handler = https.RestrictedRedirects("package")
        handler.parent = Mock()
        response = Mock()
        req = urllib.request.Request(self.url)
        headers = Message()
        headers["Location"] = "https://objects.githubusercontent.com/a"
        headers["Location"] = "https://objects.githubusercontent.com/b"
        with self.assertRaisesRegex(https.DownloadError, "INVALID_REDIRECT_LOCATION"):
            handler.http_error_302(req, response, 302, "Found", headers)
        response.read.assert_not_called()
        response.close.assert_called_once()
        handler.parent.open.assert_not_called()

    def test_metadata_redirect_closes_without_reading(self):
        handler = https.RestrictedRedirects("metadata")
        response = Mock()
        headers = Message()
        headers["Location"] = "https://objects.githubusercontent.com/a"
        with self.assertRaisesRegex(https.DownloadError, "METADATA_REDIRECT_DENIED"):
            handler.http_error_301(urllib.request.Request(self.url),
                                   response, 301, "Moved", headers)
        response.read.assert_not_called()
        response.close.assert_called_once()

    def test_redirect_strips_authorization(self):
        handler = https.RestrictedRedirects("package")
        req = urllib.request.Request(self.url, headers={"Authorization": "Bearer synthetic"})
        new = handler.redirect_request(req, None, 302, "Found", Message(),
                                       "https://objects.githubusercontent.com/a")
        self.assertIsNone(new.get_header("Authorization"))

    def test_tls_ignores_environment_ca_and_keylog(self):
        import ssl
        keylog = self.root / "keylog"
        with patch.dict(os.environ, {
            "SSL_CERT_FILE": str(self.root / "missing-ca"),
            "SSL_CERT_DIR": str(self.root / "missing-dir"),
            "SSLKEYLOGFILE": str(keylog),
        }):
            context = https.trusted_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertFalse(keylog.exists())
        self.assertIsNone(context.keylog_filename)

    def test_openssl_config_override_rejected(self):
        with patch.dict(os.environ, {"OPENSSL_CONF": "/tmp/synthetic.cnf"}):
            with self.assertRaisesRegex(https.DownloadError, "UNTRUSTED_OPENSSL_ENVIRONMENT"):
                https.trusted_context()

    def test_valid_download(self):

        response = FakeResponse(
            b"abcd", length=4
        )

        count = https.copy_bounded(
            response, self.path, 4
        )

        self.assertEqual(count, 4)

        self.assertEqual(
            self.path.read_bytes(),
            b"abcd",
        )

        self.assertEqual(
            self.path.stat().st_mode & 0o777,
            0o600,
        )

    def test_content_length_rejected_before_write(self):

        response = FakeResponse(
            b"abcd", length=1000
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "CONTENT_LENGTH_LIMIT",
        ):

            https.copy_bounded(
                response, self.path, 4
            )

        self.assertFalse(self.path.exists())

    def test_stream_without_length_bounded(self):

        response = FakeResponse(
            b"x" * 10000
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "DOWNLOAD_SIZE_LIMIT",
        ):

            https.copy_bounded(
                response, self.path, 1024
            )

        self.assertLessEqual(
            self.path.stat().st_size,
            1024,
        )

    def test_truncated_response_rejected(self):

        response = FakeResponse(
            b"abc", length=4
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "INCOMPLETE_DOWNLOAD",
        ):

            https.copy_bounded(
                response, self.path, 4
            )

    def test_empty_response_rejected(self):

        response = FakeResponse(b"")

        with self.assertRaisesRegex(
            https.DownloadError,
            "EMPTY_DOWNLOAD",
        ):

            https.copy_bounded(
                response, self.path, 4
            )

    def test_duplicate_content_length(self):

        response = FakeResponse(
            b"abcd", length=4
        )

        response.headers[
            "Content-Length"
        ] = "4"

        with self.assertRaisesRegex(
            https.DownloadError,
            "AMBIGUOUS_CONTENT_LENGTH",
        ):

            https.copy_bounded(
                response, self.path, 4
            )

    def test_content_encoding_rejected(self):

        response = FakeResponse(
            b"abcd", encoding="gzip"
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "UNEXPECTED_CONTENT_ENCODING",
        ):

            https.copy_bounded(
                response, self.path, 4
            )

    def test_existing_destination_preserved(self):

        self.path.write_bytes(b"preserve")

        with self.assertRaises(FileExistsError):

            https.copy_bounded(
                FakeResponse(b"abcd"),
                self.path,
                4,
            )

        self.assertEqual(
            self.path.read_bytes(),
            b"preserve",
        )

    def test_symlink_preserved(self):

        original = self.root / "original"

        original.write_bytes(b"preserve")

        self.path.symlink_to(original)

        with self.assertRaises(OSError):

            https.copy_bounded(
                FakeResponse(b"abcd"),
                self.path,
                4,
            )

        self.assertEqual(
            original.read_bytes(),
            b"preserve",
        )

    def test_cross_platform_source_rejected(self):

        invalid = self.url.replace(
            "firmware-21-ng-",
            "firmware-21-ne-",
        )

        with self.assertRaisesRegex(
            https.DownloadError,
            "ASSET_PLATFORM_MISMATCH",
        ):

            https.source_kind(invalid)

    def test_explicit_limit_required(self):

        provider = transport.GitHubTransport(
            laboratory=True,
        )

        with self.assertRaisesRegex(
            transport.FirmwareTransportError,
            "EXPLICIT_DOWNLOAD_LIMIT_REQUIRED",
        ):

            provider.command(
                self.url, self.path
            )


if __name__ == "__main__":

    unittest.main()
