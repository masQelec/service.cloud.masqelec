# -*- coding: utf-8 -*-

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_manifest as manifest
from lib import firmware_package as package
from lib import firmware_signature as signature
from lib import firmware_storage as storage
from lib import firmware_transport as transport
from lib import firmware_version as version

import test_firmware_package as package_tests

from test_firmware_manifest import (
    fixture,
    encode,
    NG,
    NE,
)


class FirmwareTransportTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)

        self.root = self.base / "firmware"
        self.update = self.base / ".update"
        self.update.mkdir(mode=0o700)

        self.manager = storage.FirmwareWorkspace(
            self.root,
            self.update,
            laboratory=True,
        )

        self.manager.initialize()

        self.remote = self.base / "remote"
        self.remote.mkdir()

        self.binary = self.base / "fake-rclone"

        self.binary.write_text(
            "#!" + sys.executable + "\n"
            + '''
import pathlib
import shutil
import sys
import time

args = sys.argv[1:]

assert args[0] == "copyto"

source = args[1]
destination = pathlib.Path(args[2])

root = pathlib.Path(__file__).parent / "remote"

if source == "test:failure":
    destination.write_bytes(b"partial")
    sys.exit(7)

if source == "test:slow":
    destination.write_bytes(b"partial")
    time.sleep(60)
    sys.exit(0)

if source == "test:large":
    destination.write_bytes(b"x" * 8192)
    sys.exit(0)

if source == "test:empty":
    destination.touch()
    sys.exit(0)

if source == "test:extra":
    destination.write_bytes(b"correct")
    (destination.parent / "unexpected").touch()
    sys.exit(0)

name = source.split(":", 1)[1]

shutil.copyfile(root / name, destination)
'''
        )

        self.binary.chmod(0o700)

        self.transport = transport.RcloneTransport(
            binary=self.binary,
            laboratory=True,
        )

        self.private = self.base / "private.pem"
        self.public = self.base / "public.pem"

        self.openssl(
            "genpkey",
            "-algorithm", "ED25519",
            "-out", str(self.private),
        )

        self.openssl(
            "pkey",
            "-in", str(self.private),
            "-pubout",
            "-out", str(self.public),
        )

        self.public_bytes = self.public.read_bytes()

    @staticmethod
    def openssl(*arguments):

        subprocess.run(
            ["/usr/bin/openssl", *arguments],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=30,
        )

    @staticmethod
    def never_abort():

        return False

    def remote_path(self, source):

        return self.remote / source.split(":", 1)[1]

    def publish(self, target=NG, enabled=True):

        build_dir = self.base / "build"
        build_dir.mkdir(exist_ok=True)

        builder = package_tests.FirmwarePackageTests()
        builder.folder = build_dir

        path, data = builder.build(
            target=target
        )

        data["enabled"] = enabled

        publication = manifest.parse_manifest(
            encode(data), target
        )

        destination = self.remote_path(
            transport.remote_source(
                target,
                "manifest",
            )
        )

        destination.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        destination.write_bytes(encode(data))

        signed = self.remote_path(
            transport.remote_source(
                target,
                "signature",
            )
        )

        self.openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(self.private),
            "-rawin",
            "-in", str(destination),
            "-out", str(signed),
        )

        release_path = (
            destination.parent
            / "releases"
            / path.name
        )

        release_path.parent.mkdir(
            exist_ok=True
        )

        release_path.write_bytes(
            path.read_bytes()
        )

        return publication

    def fetch(self, target=NG):

        return transport.fetch_release(
            self.manager,
            self.transport,
            target,
            self.public_bytes,
            abort_requested=self.never_abort,
        )

    def download(
        self,
        release,
        *,
        authorized=True,
        local_version="21.2.5",
        addon_version="2.3.11",
    ):

        return transport.download_package(
            self.manager,
            self.transport,
            release,
            self.public_bytes,
            version.FirmwareIdentity(
                local_version
            ),
            addon_version,
            authorized=authorized,
            abort_requested=self.never_abort,
        )

    def direct_transfer(
        self,
        source,
        *,
        max_bytes=4096,
        exact_bytes=None,
        timeout_seconds=5,
        abort_requested=None,
    ):

        directory = self.manager.new_candidate()

        return self.transport.transfer(
            source,
            directory / "download.bin",
            max_bytes=max_bytes,
            exact_bytes=exact_bytes,
            timeout_seconds=timeout_seconds,
            abort_requested=(
                self.never_abort
                if abort_requested is None
                else abort_requested
            ),
        )

    def test_exact_ng_routes(self):

        self.assertEqual(
            transport.remote_source(
                NG, "manifest"
            ),
            "masqelec:masqelec/firmware/21/"
            "Amlogic-ng.arm/manifest.json",
        )

        self.assertEqual(
            transport.remote_source(
                NG, "signature"
            ),
            "masqelec:masqelec/firmware/21/"
            "Amlogic-ng.arm/manifest.sig",
        )

    def test_exact_ne_route(self):

        self.assertEqual(
            transport.remote_source(
                NE, "manifest"
            ),
            "masqelec:masqelec/firmware/21/"
            "Amlogic-ne.aarch64/manifest.json",
        )

    def test_exact_package_route(self):

        publication = self.publish()

        self.assertEqual(
            transport.remote_source(
                NG, "package", publication
            ),
            "masqelec:masqelec/firmware/21/"
            "Amlogic-ng.arm/releases/"
            + publication.package.filename,
        )

    def test_cross_platform_route_rejected(self):

        publication = self.publish()

        with self.assertRaises(
            transport.FirmwareTransportError
        ):

            transport.remote_source(
                NE, "package", publication
            )

    def test_unknown_resource_rejected(self):

        with self.assertRaises(
            transport.FirmwareTransportError
        ):

            transport.remote_source(
                NG, "../update"
            )

    def test_runtime_disabled(self):

        with self.assertRaisesRegex(
            transport.FirmwareTransportError,
            "^FIRMWARE_RUNTIME_DISABLED$",
        ):

            transport.RcloneTransport()

    def test_transfer_failure(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^RCLONE_TRANSFER_FAILED$",
            ):

                self.direct_transfer(
                    "test:failure"
                )

        self.assertEqual(
            list(self.update.iterdir()), []
        )

    def test_transfer_timeout(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_TIMEOUT$",
            ):

                self.direct_transfer(
                    "test:slow",
                    timeout_seconds=1,
                )

    def test_transfer_cancelled_before_start(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_CANCELLED$",
            ):

                self.direct_transfer(
                    "test:slow",
                    abort_requested=lambda: True,
                )

    def test_transfer_cancelled_during_download(self):

        calls = 0

        def abort():

            nonlocal calls

            calls += 1

            return calls >= 3

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_CANCELLED$",
            ):

                self.direct_transfer(
                    "test:slow",
                    abort_requested=abort,
                )

    def test_invalid_abort_result(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^INVALID_ABORT_RESULT$",
            ):

                self.direct_transfer(
                    "test:slow",
                    abort_requested=lambda: None,
                )

    def test_transfer_size_limit(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_SIZE_LIMIT_EXCEEDED$",
            ):

                self.direct_transfer(
                    "test:large"
                )

    def test_empty_transfer_rejected(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^INVALID_TRANSFER_SIZE$",
            ):

                self.direct_transfer(
                    "test:empty"
                )

    def test_unexpected_transfer_output(self):

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^UNEXPECTED_TRANSFER_OUTPUT$",
            ):

                self.direct_transfer(
                    "test:extra"
                )

    def test_exact_size_required(self):

        path = self.remote / "small"
        path.write_bytes(b"1234")

        with self.manager.locked():

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_SIZE_MISMATCH$",
            ):

                self.direct_transfer(
                    "test:small",
                    exact_bytes=5,
                )

    def test_private_transfer_permissions(self):

        path = self.remote / "small"
        path.write_bytes(b"1234")

        with self.manager.locked():

            result = self.direct_transfer(
                "test:small",
                exact_bytes=4,
            )

            self.assertEqual(
                result.stat().st_mode & 0o777,
                0o600,
            )

    def test_existing_destination_preserved(self):

        with self.manager.locked():

            directory = (
                self.manager.new_candidate()
            )

            destination = directory / "download.bin"

            destination.write_bytes(b"preserve")

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^TRANSFER_DIRECTORY_NOT_EMPTY$",
            ):

                self.transport.transfer(
                    "test:failure",
                    destination,
                    max_bytes=4096,
                    timeout_seconds=5,
                    abort_requested=self.never_abort,
                )

            self.assertEqual(
                destination.read_bytes(),
                b"preserve",
            )

    def test_fetch_authenticated_ng(self):

        expected = self.publish()

        with self.manager.locked():

            release = self.fetch()

            self.assertEqual(
                release.publication,
                expected,
            )

    def test_fetch_authenticated_ne(self):

        expected = self.publish(target=NE)

        with self.manager.locked():

            release = self.fetch(NE)

            self.assertEqual(
                release.publication,
                expected,
            )

    def test_invalid_signature_blocks_release(self):

        self.publish()

        signed = self.remote_path(
            transport.remote_source(
                NG, "signature"
            )
        )

        signed.write_bytes(b"x" * 64)

        with self.manager.locked():

            with self.assertRaises(
                signature.FirmwareSignatureError
            ):

                self.fetch()

    def test_download_requires_authorization(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            before = set(
                self.manager.workspace.iterdir()
            )

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^FIRMWARE_DOWNLOAD_NOT_AUTHORIZED$",
            ):

                self.download(
                    release,
                    authorized=False,
                )

            self.assertEqual(
                before,
                set(
                    self.manager.workspace.iterdir()
                ),
            )

    def test_disabled_release_blocks_download(self):

        self.publish(enabled=False)

        with self.manager.locked():

            release = self.fetch()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^RELEASE_DISABLED$",
            ):

                self.download(release)

    def test_old_director_blocks_download(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^DIRECTOR_UPDATE_REQUIRED$",
            ):

                self.download(
                    release,
                    addon_version="2.3.10",
                )

    def test_unsupported_source_blocks_download(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^UNSUPPORTED_SOURCE_VERSION$",
            ):

                self.download(
                    release,
                    local_version="21.1",
                )

    def test_insufficient_space_blocks_download(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            with patch.object(
                storage,
                "available_bytes",
                return_value=0,
            ):

                with self.assertRaisesRegex(
                    transport.FirmwareTransportError,
                    "^INSUFFICIENT_STORAGE_SPACE$",
                ):

                    self.download(release)

    def test_valid_package_download(self):

        expected = self.publish()

        with self.manager.locked():

            release = self.fetch()

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                downloaded = self.download(
                    release
                )

            self.assertEqual(
                downloaded.publication,
                expected,
            )

            self.assertEqual(
                downloaded.validation.sha256,
                expected.package.sha256,
            )

            self.assertTrue(
                downloaded.path.exists()
            )

        self.assertEqual(
            list(self.update.iterdir()), []
        )

    def test_corrupted_package_rejected(self):

        publication = self.publish()

        path = self.remote_path(
            transport.remote_source(
                NG,
                "package",
                publication,
            )
        )

        with path.open("r+b") as stream:

            stream.seek(0)
            stream.write(b"BAD")

        with self.manager.locked():

            release = self.fetch()

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                with self.assertRaisesRegex(
                    package.FirmwarePackageError,
                    "^PACKAGE_SHA256_MISMATCH$",
                ):

                    self.download(release)

        self.assertEqual(
            list(self.update.iterdir()), []
        )

    def test_modified_release_context_rejected(self):

        self.publish()

        with self.manager.locked():

            release = self.fetch()

            data = fixture()
            data["release_sequence"] = 99

            wrong = manifest.parse_manifest(
                encode(data),
                NG,
            )

            forged = (
                transport.AuthenticatedRelease(
                    wrong,
                    release.raw_manifest,
                    release.raw_signature,
                )
            )

            with self.assertRaisesRegex(
                transport.FirmwareTransportError,
                "^RELEASE_CONTEXT_CHANGED$",
            ):

                self.download(forged)

    def test_workspace_lock_required(self):

        with self.assertRaisesRegex(
            storage.FirmwareStorageError,
            "^FIRMWARE_LOCK_REQUIRED$",
        ):

            self.fetch()


if __name__ == "__main__":
    unittest.main()
