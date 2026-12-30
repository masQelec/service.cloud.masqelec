# -*- coding: utf-8 -*-

import hashlib
import os
import subprocess
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from unittest.mock import patch

from lib import firmware_manifest as manifest
from lib import firmware_signature as signature
from lib import firmware_state as state
from lib import firmware_storage as storage
from lib import firmware_transport as transport

from test_firmware_manifest import (
    fixture,
    encode,
    NG,
    NE,
)


class FirmwareStateTests(unittest.TestCase):

    def setUp(self):

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)

        self.update = self.base / ".update"
        self.update.mkdir(mode=0o700)

        self.root = self.base / "firmware"

        self.manager = storage.FirmwareWorkspace(
            self.root,
            self.update,
            laboratory=True,
        )

        self.manager.initialize()

        self.lock = self.manager.locked()
        self.lock.__enter__()

        self.addCleanup(
            self.lock.__exit__,
            None,
            None,
            None,
        )

        self.registry = state.FirmwareReleaseState(
            self.manager, NG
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

        self.key = self.public.read_bytes()

    @staticmethod
    def openssl(*arguments):

        subprocess.run(
            ["/usr/bin/openssl", *arguments],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=30,
        )

    def release(
        self,
        sequence=1,
        *,
        enabled=True,
        sha256=None,
        target=NG,
    ):

        data = fixture(target)

        data["release_sequence"] = sequence
        data["enabled"] = enabled

        if sha256 is not None:

            data["package"]["sha256"] = sha256

        raw = encode(data)

        source = self.base / "manifest.json"
        signed = self.base / "manifest.sig"

        source.write_bytes(raw)

        self.openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(self.private),
            "-rawin",
            "-in", str(source),
            "-out", str(signed),
        )

        return transport.AuthenticatedRelease(
            manifest.parse_manifest(raw, target),
            raw,
            signed.read_bytes(),
        )

    def initialize(self):

        return self.registry.initialize(
            authorized=True
        )

    def observe(self, release):

        return self.registry.observe(
            release,
            self.key,
        )

    def test_explicit_initialization(self):

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^STATE_INITIALIZATION_NOT_AUTHORIZED$",
        ):

            self.registry.initialize()

        self.assertFalse(
            self.registry.path.exists()
        )

    def test_missing_state_blocks_read(self):

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^STATE_NOT_INITIALIZED$",
        ):

            self.registry.read()

    def test_initial_state(self):

        result = self.initialize()

        self.assertEqual(
            result["highest_sequence"], 0
        )

        self.assertIsNone(
            result["manifest_sha256"]
        )

        self.assertEqual(
            result["failed_packages"], []
        )

    def test_private_state_permissions(self):

        self.initialize()

        self.assertEqual(
            self.registry.path.stat().st_mode
            & 0o777,
            0o600,
        )

    def test_new_release_persisted(self):

        self.initialize()

        release = self.release(5)

        self.assertEqual(
            self.observe(release),
            "NEW_RELEASE",
        )

        observed = self.registry.read()

        self.assertEqual(
            observed["highest_sequence"], 5
        )

        self.assertEqual(
            observed["manifest_sha256"],
            hashlib.sha256(
                release.raw_manifest
            ).hexdigest(),
        )

    def test_known_release(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        self.assertEqual(
            self.observe(release),
            "KNOWN_RELEASE",
        )

    def test_old_release_rejected(self):

        self.initialize()

        self.observe(self.release(5))

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^RELEASE_SEQUENCE_ROLLBACK$",
        ):

            self.observe(self.release(4))

        self.assertEqual(
            self.registry.read()[
                "highest_sequence"
            ],
            5,
        )

    def test_conflicting_sequence_rejected(self):

        self.initialize()

        self.observe(self.release(5))

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^RELEASE_SEQUENCE_CONFLICT$",
        ):

            self.observe(
                self.release(
                    5, enabled=False
                )
            )

    def test_disabled_release_advances_sequence(self):

        self.initialize()

        old = self.release(5)

        self.observe(old)

        self.observe(
            self.release(6, enabled=False)
        )

        self.assertEqual(
            self.registry.read()[
                "highest_sequence"
            ],
            6,
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^RELEASE_SEQUENCE_ROLLBACK$",
        ):

            self.observe(old)

    def test_signature_required_before_state_change(self):

        self.initialize()

        valid = self.release(5)

        forged = transport.AuthenticatedRelease(
            valid.publication,
            valid.raw_manifest,
            b"x" * 64,
        )

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):

            self.observe(forged)

        self.assertEqual(
            self.registry.read()[
                "highest_sequence"
            ],
            0,
        )

    def test_modified_publication_rejected(self):

        self.initialize()

        first = self.release(5)
        second = self.release(6)

        forged = transport.AuthenticatedRelease(
            second.publication,
            first.raw_manifest,
            first.raw_signature,
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^RELEASE_CONTEXT_CHANGED$",
        ):

            self.observe(forged)

    def test_platform_isolation(self):

        self.initialize()

        self.observe(self.release(8))

        other = state.FirmwareReleaseState(
            self.manager, NE
        )

        other.initialize(
            authorized=True
        )

        other.observe(
            self.release(2, target=NE),
            self.key,
        )

        self.assertNotEqual(
            self.registry.path,
            other.path,
        )

        self.assertEqual(
            other.read()["highest_sequence"],
            2,
        )

        self.assertEqual(
            self.registry.read()[
                "highest_sequence"
            ],
            8,
        )

    def test_generation_isolation(self):

        original = self.registry.path

        with patch(
            "lib.firmware_policy.FIRMWARE_GENERATION",
            "22",
        ):

            future = state.FirmwareReleaseState(
                self.manager, NG
            )

        self.assertNotEqual(
            original,
            future.path,
        )

    def test_wrong_platform_manifest_rejected(self):

        self.initialize()

        with self.assertRaises(
            manifest.FirmwareManifestError
        ):

            self.observe(
                self.release(3, target=NE)
            )

    def test_state_survives_new_instance(self):

        self.initialize()

        self.observe(self.release(7))

        reopened = state.FirmwareReleaseState(
            self.manager, NG
        )

        self.assertEqual(
            reopened.read()[
                "highest_sequence"
            ],
            7,
        )

    def test_initialize_does_not_reset_state(self):

        self.initialize()

        self.observe(self.release(7))

        observed = self.initialize()

        self.assertEqual(
            observed["highest_sequence"],
            7,
        )

    def test_corrupted_state_not_reset(self):

        self.initialize()

        self.registry.path.write_bytes(
            b"invalid json"
        )

        with self.assertRaises(
            state.FirmwareStateError
        ):

            self.initialize()

        self.assertEqual(
            self.registry.path.read_bytes(),
            b"invalid json",
        )

    def test_duplicate_state_fields_rejected(self):

        self.initialize()

        self.registry.path.write_bytes(
            b'{"schema":1,"schema":1}'
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^DUPLICATE_STATE_FIELD$",
        ):

            self.registry.read()

    def test_unknown_state_field_rejected(self):

        data = self.initialize()

        data["unknown"] = True

        self.registry.path.write_bytes(
            state.encode_state(data)
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^INVALID_STATE_FIELDS$",
        ):

            self.registry.read()

    def test_wrong_state_context_rejected(self):

        data = self.initialize()

        data["target"] = NE

        self.registry.path.write_bytes(
            state.encode_state(data)
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^STATE_CONTEXT_MISMATCH$",
        ):

            self.registry.read()

    def test_invalid_state_sequence(self):

        data = self.initialize()

        data["highest_sequence"] = True

        self.registry.path.write_bytes(
            state.encode_state(data)
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^INVALID_STATE_SEQUENCE$",
        ):

            self.registry.read()

    def test_state_symlink_rejected(self):

        self.initialize()

        other = self.base / "other.json"

        self.registry.path.rename(other)
        self.registry.path.symlink_to(other)

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^UNSAFE_STATE_FILE$",
        ):

            self.registry.read()

    def test_state_hardlink_rejected(self):

        self.initialize()

        os.link(
            self.registry.path,
            self.base / "linked-state.json",
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^UNSAFE_STATE_FILE$",
        ):

            self.registry.read()

    def test_unsafe_permissions_rejected(self):

        self.initialize()

        self.registry.path.chmod(0o644)

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^UNSAFE_STATE_FILE$",
        ):

            self.registry.read()

    def test_oversized_state_rejected(self):

        self.initialize()

        self.registry.path.write_bytes(
            b"x" * (state.MAX_STATE_BYTES + 1)
        )

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^INVALID_STATE_SIZE$",
        ):

            self.registry.read()

    def test_missing_state_after_initialization(self):

        self.initialize()

        self.observe(self.release(7))

        self.registry.path.unlink()

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^STATE_NOT_INITIALIZED$",
        ):

            self.observe(self.release(8))

        self.assertFalse(
            self.registry.path.exists()
        )

    def test_atomic_replace_failure_preserves_state(self):

        self.initialize()

        self.observe(self.release(5))

        before = self.registry.path.read_bytes()

        release = self.release(6)

        with patch.object(
            state.os,
            "replace",
            side_effect=OSError("test"),
        ):

            with self.assertRaisesRegex(
                state.FirmwareStateError,
                "^STATE_WRITE_FAILED$",
            ):

                self.observe(release)

        self.assertEqual(
            self.registry.path.read_bytes(),
            before,
        )

        self.assertEqual(
            list(self.manager.state.iterdir()),
            [self.registry.path],
        )

    def test_directory_sync_failure_blocks_operation(self):

        self.initialize()

        release = self.release(5)

        with patch.object(
            state,
            "sync_file_directory",
            side_effect=OSError("test"),
        ):

            with self.assertRaisesRegex(
                state.FirmwareStateError,
                "^STATE_WRITE_FAILED$",
            ):

                self.observe(release)

        # replace puede haberse completado.
        # No afirmar que el estado anterior permanece.
        self.assertEqual(
            self.registry.read()[
                "highest_sequence"
            ],
            5,
        )

        self.assertEqual(
            self.observe(release),
            "KNOWN_RELEASE",
        )

    def test_failure_record_requires_authorization(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^FAILURE_RECORD_NOT_AUTHORIZED$",
        ):

            self.registry.record_failure(
                release,
                self.key,
            )

    def test_failed_package_blocked(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        result = self.registry.record_failure(
            release,
            self.key,
            authorized=True,
        )

        self.assertEqual(
            result,
            "FAILURE_RECORDED",
        )

        self.assertTrue(
            self.registry.package_blocked(
                release.publication.package.sha256
            )
        )

    def test_failure_block_survives_new_sequence(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        self.registry.record_failure(
            release,
            self.key,
            authorized=True,
        )

        newer = self.release(6)

        self.observe(newer)

        self.assertTrue(
            self.registry.package_blocked(
                newer.publication.package.sha256
            )
        )

    def test_distinct_package_not_blocked(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        self.registry.record_failure(
            release,
            self.key,
            authorized=True,
        )

        different = self.release(
            6, sha256="c" * 64
        )

        self.observe(different)

        self.assertFalse(
            self.registry.package_blocked(
                different.publication.package.sha256
            )
        )

    def test_duplicate_failure_idempotent(self):

        self.initialize()

        release = self.release(5)

        self.observe(release)

        for _ in range(2):

            self.registry.record_failure(
                release,
                self.key,
                authorized=True,
            )

        self.assertEqual(
            self.registry.read()[
                "failed_packages"
            ],
            [
                release.publication.package.sha256
            ],
        )

    def test_stale_failure_context_rejected(self):

        self.initialize()

        old = self.release(5)

        self.observe(old)
        self.observe(self.release(6))

        with self.assertRaisesRegex(
            state.FirmwareStateError,
            "^FAILURE_RELEASE_NOT_CURRENT$",
        ):

            self.registry.record_failure(
                old,
                self.key,
                authorized=True,
            )

    def test_failure_history_limit(self):

        self.initialize()

        first = self.release(
            5, sha256="b" * 64
        )

        self.observe(first)

        self.registry.record_failure(
            first,
            self.key,
            authorized=True,
        )

        second = self.release(
            6, sha256="c" * 64
        )

        self.observe(second)

        with patch.object(
            state,
            "MAX_FAILED_PACKAGES",
            1,
        ):

            with self.assertRaisesRegex(
                state.FirmwareStateError,
                "^FAILURE_HISTORY_FULL$",
            ):

                self.registry.record_failure(
                    second,
                    self.key,
                    authorized=True,
                )

        self.assertTrue(
            self.registry.package_blocked(
                "b" * 64
            )
        )

    def test_lock_required(self):

        self.initialize()

        unlocked = storage.FirmwareWorkspace(
            self.root,
            self.update,
            laboratory=True,
        )

        other = state.FirmwareReleaseState(
            unlocked, NG
        )

        with self.assertRaisesRegex(
            storage.FirmwareStorageError,
            "^FIRMWARE_LOCK_REQUIRED$",
        ):

            other.read()

    def test_update_directory_untouched(self):

        self.initialize()

        self.observe(self.release(5))

        self.assertEqual(
            list(self.update.iterdir()),
            [],
        )


if __name__ == "__main__":
    unittest.main()
