"""Integracion GitHub sin acceso a red ni instalacion real."""

import json
import sys
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_github as github
from lib import firmware_manifest as manifest
from lib import firmware_package as package
from lib import firmware_signature as signature
from lib import firmware_storage as storage
from lib import firmware_transport as transport

import test_firmware_transport as fixtures
import test_firmware_package as package_tests

from test_firmware_manifest import encode, NG, NE


class GitHubIntegrationTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.FirmwareTransportTests(
            "test_fetch_authenticated_ng"
        )

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        self.manager = self.fixture.manager
        self.base = self.fixture.base
        self.public = self.fixture.public_bytes

        self.provider = transport.GitHubTransport(
            binary=Path(sys.executable).absolute(),
            laboratory=True,
        )

        self.fixture.transport = self.provider

        self.remote = self.base / "github"
        self.remote.mkdir(mode=0o700)

        self.helper = self.base / "fake_https.py"

        self.helper.write_text(
            '''
import json
import pathlib
import sys
import time

source, destination, maximum = sys.argv[1:]

destination = pathlib.Path(destination)
maximum = int(maximum)

root = pathlib.Path(__file__).parent / "github"

mapping = json.loads(
    (root / "routes.json").read_text()
)

mode_path = root / "mode"

mode = (
    mode_path.read_text()
    if mode_path.exists()
    else "normal"
)

if mode == "slow":

    destination.write_bytes(b"partial")
    time.sleep(60)

if mode == "failed":

    destination.write_bytes(b"partial")
    sys.exit(1)

if mode == "oversized":

    destination.write_bytes(
        b"x" * (maximum + 1)
    )

    sys.exit(1)

if source not in mapping:

    sys.exit(1)

raw = (root / mapping[source]).read_bytes()

if len(raw) > maximum:

    sys.exit(1)

with destination.open("xb") as stream:

    stream.write(raw)

'''
        )

        patcher = patch.object(
            transport,
            "HTTPS_DOWNLOADER",
            self.helper,
        )

        patcher.start()
        self.addCleanup(patcher.stop)

        self.routes = {}

    def set_mode(self, mode):

        (self.remote / "mode").write_text(mode)

    def store(self, url, raw):

        name = "resource-" + str(len(self.routes))

        (self.remote / name).write_bytes(raw)

        self.routes[url] = name

        (self.remote / "routes.json").write_text(
            json.dumps(self.routes)
        )

        return self.remote / name

    def publish(
        self,
        target=NG,
        enabled=True,
        *,
        schema=1,
    ):

        folder = self.base / "build"
        folder.mkdir(exist_ok=True)

        builder = package_tests.FirmwarePackageTests()

        builder.folder = folder

        path, data = builder.build(
            target=target
        )

        data["enabled"] = enabled
        data["release_sequence"] = 2

        if schema == 2:

            data["schema"] = 2
            data.pop("source_versions")
            data["minimum_addon_version"] = "2.3.20"

        elif schema != 1:

            raise ValueError("UNSUPPORTED_TEST_SCHEMA")

        raw_manifest = encode(data)

        publication = manifest.parse_manifest(
            raw_manifest, target
        )

        raw_path = self.base / "manifest.json"
        sig_path = self.base / "manifest.sig"

        raw_path.write_bytes(raw_manifest)

        self.fixture.openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(self.fixture.private),
            "-rawin",
            "-in", str(raw_path),
            "-out", str(sig_path),
        )

        self.raw_manifest = raw_manifest
        self.raw_signature = sig_path.read_bytes()

        envelope = github.encode_publication(
            self.raw_manifest,
            self.raw_signature,
        )

        self.metadata_path = self.store(
            github.publication_url(target),
            envelope,
        )

        if enabled:

            self.package_path = self.store(
                github.package_url(publication),
                path.read_bytes(),
            )

        return publication

    def fetch(self, target=NG):

        return transport.fetch_release(
            self.manager,
            self.provider,
            target,
            self.public,
            abort_requested=lambda: False,
        )

    def download(self, release):

        with patch.object(
            storage,
            "available_bytes",
            return_value=1024**3,
        ):

            return self.fixture.download(
                release
            )

    def workspace(self):

        return set(
            self.manager.workspace.iterdir()
        )

    def test_complete_ng_download(self):

        expected = self.publish(NG)

        with self.manager.locked():

            release = self.fetch(NG)

            downloaded = self.download(release)

            self.assertEqual(
                downloaded.publication,
                expected,
            )

            self.assertEqual(
                downloaded.validation.sha256,
                expected.package.sha256,
            )

        self.assertEqual(
            list(self.fixture.update.iterdir()),
            [],
        )

    def test_complete_ne_download(self):

        expected = self.publish(NE)

        with self.manager.locked():

            release = self.fetch(NE)

            downloaded = self.download(release)

            self.assertEqual(
                downloaded.publication,
                expected,
            )

            self.assertEqual(
                downloaded.validation.sha256,
                expected.package.sha256,
            )

    def test_metadata_preserves_original_bytes(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            self.assertEqual(
                release.raw_manifest,
                self.raw_manifest,
            )

            self.assertEqual(
                release.raw_signature,
                self.raw_signature,
            )

    def test_metadata_candidate_removed(self):

        self.publish()

        with self.manager.locked():

            before = self.workspace()

            self.fetch()

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_invalid_signature_removed(self):

        self.publish()

        self.metadata_path.write_bytes(
            github.encode_publication(
                self.raw_manifest,
                b"x" * 64,
            )
        )

        with self.manager.locked():

            before = self.workspace()

            with self.assertRaises(
                signature.FirmwareSignatureError
            ):

                self.fetch()

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_invalid_envelope_removed(self):

        self.publish()

        self.metadata_path.write_bytes(
            b'{"invalid":true}'
        )

        with self.manager.locked():

            before = self.workspace()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "INVALID_GITHUB_PUBLICATION",
            ):

                self.fetch()

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_cross_platform_metadata_rejected(self):

        self.publish(NE)

        self.store(
            github.publication_url(NG),
            self.metadata_path.read_bytes(),
        )

        with self.manager.locked():

            before = self.workspace()

            with self.assertRaises(
                manifest.FirmwareManifestError
            ):

                self.fetch(NG)

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_disabled_publication(self):

        self.publish(enabled=False)

        with self.manager.locked():

            release = self.fetch()

            before = self.workspace()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "RELEASE_DISABLED",
            ):

                self.download(release)

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_corrupted_package_removed(self):

        self.publish()

        raw = self.package_path.read_bytes()

        self.package_path.write_bytes(
            b"BAD" + raw[3:]
        )

        with self.manager.locked():

            release = self.fetch()

            before = self.workspace()

            with self.assertRaisesRegex(
                package.FirmwarePackageError,
                "PACKAGE_SHA256_MISMATCH",
            ):

                self.download(release)

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_repeated_https_failures_removed(self):

        self.publish()
        self.set_mode("failed")

        with self.manager.locked():

            before = self.workspace()

            for _ in range(10):

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "HTTPS_TRANSFER_FAILED",
                ):

                    self.fetch()

                self.assertEqual(
                    self.workspace(),
                    before,
                )

    def test_oversized_metadata_removed(self):

        self.publish()
        self.set_mode("oversized")

        with self.manager.locked():

            before = self.workspace()

            with self.assertRaises(
                transport.FirmwareTransportError
            ):

                self.fetch()

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_timeout_removes_candidate(self):

        self.publish()
        self.set_mode("slow")

        with self.manager.locked():

            before = self.workspace()

            with patch.object(
                transport,
                "METADATA_TIMEOUT_SECONDS",
                1,
            ):

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "TRANSFER_TIMEOUT",
                ):

                    self.fetch()

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_abort_removes_candidate(self):

        self.publish()
        self.set_mode("slow")

        calls = 0

        def abort():

            nonlocal calls
            calls += 1

            return calls >= 7

        with self.manager.locked():

            before = self.workspace()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "TRANSFER_CANCELLED",
            ):

                transport.fetch_release(
                    self.manager,
                    self.provider,
                    NG,
                    self.public,
                    abort_requested=abort,
                )

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_missing_package_removed(self):

        self.publish()

        self.package_path.unlink()

        with self.manager.locked():

            release = self.fetch()

            before = self.workspace()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "HTTPS_TRANSFER_FAILED",
            ):

                self.download(release)

            self.assertEqual(
                self.workspace(),
                before,
            )

    def test_unknown_workspace_content_preserved(self):

        self.publish()

        with self.manager.locked():

            unknown = (
                self.manager.workspace
                / "unknown-preserve"
            )

            unknown.mkdir(mode=0o700)

            marker = unknown / "important"
            marker.write_bytes(b"preserve")

            self.fetch()

            self.assertEqual(
                marker.read_bytes(),
                b"preserve",
            )


if __name__ == "__main__":
    unittest.main()
