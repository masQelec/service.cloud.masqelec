"""Ciclo integral GitHub NG/NE sin red ni reinicio real."""

import json
import tarfile
import tempfile
import threading
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from pathlib import Path
from unittest.mock import Mock, patch

from lib import firmware_activity as activity
from lib import firmware_coordinator as coordinator
from lib import firmware_cycle as cycle
from lib import firmware_github as github
from lib import firmware_install as install
from lib import firmware_policy as policy
from lib import firmware_post_boot as post
from lib import firmware_prepare as prepare
from lib import firmware_reboot as reboot
from lib import firmware_resume as resume
from lib import firmware_storage as storage
from lib import firmware_transaction as tx
from lib import firmware_ui as prompt
from lib import firmware_transport as transport
from lib import firmware_version as version

import test_firmware_github_integration as integration

from test_firmware_manifest import encode, NG, NE


class GitHubCycleTests(unittest.TestCase):

    def setUp(self):

        self.lab = integration.GitHubIntegrationTests(
            "test_complete_ng_download"
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.manager = self.lab.manager

        self.assertTrue(
            self.manager.laboratory
        )

        self.assertTrue(
            self.lab.base.resolve().is_relative_to(
                Path(tempfile.gettempdir()).resolve()
            )
        )

        self.assertFalse(
            policy.RUNTIME_ENABLED
        )

        self.flash = self.lab.base / "flash"

        self.flash.mkdir(mode=0o700)

        self.kernel = self.flash / "kernel.img"
        self.system = self.flash / "SYSTEM"

        self.library = threading.Lock()
        self.pvr = threading.Lock()

        self.timestamp = 1000.0

        self.addon_version = "2.3.11"
        self.schema = 1

        self.identity = version.FirmwareIdentity(
            "21.2.5"
        )

        self.installed = None

        self.activity_status = activity.IDLE

        self.healthy = True
        self.health_calls = 0

        self.calls = []
        self.remote_calls = []

        self.abort = False

        self.space = patch.object(
            storage,
            "available_bytes",
            return_value=1024**3,
        )

        self.space.start()

        self.addCleanup(
            self.space.stop
        )

        original_fetch = transport.fetch_release

        def counted_fetch(*args, **kwargs):

            self.remote_calls.append(
                "metadata"
            )

            return original_fetch(
                *args, **kwargs
            )

        fetch_patch = patch.object(
            transport,
            "fetch_release",
            side_effect=counted_fetch,
        )

        fetch_patch.start()

        self.addCleanup(
            fetch_patch.stop
        )

    def activity_check(self):

        return activity.decision(
            self.activity_status
        )

    def flash_check(self, publication):

        self.assertEqual(
            publication.target,
            self.target,
        )

        return storage.SpaceDecision(
            1024**3,
            32 * storage.MIB,
        )

    def health(self, publication):

        self.health_calls += 1

        self.assertEqual(
            publication,
            self.publication,
        )

        return self.healthy

    def request_reboot(self):

        self.assertTrue(
            self.library.locked()
        )

        self.assertTrue(
            self.pvr.locked()
        )

        self.assertEqual(
            self.director.journal.read()["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertTrue(
            self.destination.is_file()
        )

        self.calls.append(
            "SIMULATED_REBOOT"
        )

        return install.ACCEPTED

    def build(self, initialize=True):

        self.director = (
            coordinator.build_laboratory_cycle(
                manager=self.manager,
                target=self.target,
                trusted_public_key=self.lab.public,
                transport_provider=self.lab.provider,
                library_lock=self.library,
                pvr_lock=self.pvr,
                kernel_path=self.kernel,
                system_path=self.system,
                identity_provider=lambda: self.identity,
                installed_identity_provider=lambda: (
                    self.installed
                ),
                addon_version_provider=lambda: self.addon_version,
                activity_check=self.activity_check,
                reboot_check=lambda: (
                    reboot.RebootDecision(
                        reboot.READY
                    )
                ),
                flash_check=self.flash_check,
                health_provider=self.health,
                abort_requested=lambda: self.abort,
                simulated_reboot=self.request_reboot,
                initialize_registry=initialize,
            )
        )

        self.director.clock = (
            lambda: self.timestamp
        )

        return self.director

    def initialize(self, target=NG, enabled=True):

        self.target = target

        self.publication = self.lab.publish(
            target,
            enabled=enabled,
            schema=self.schema,
        )

        self.assertEqual(
            self.publication.schema,
            self.schema,
        )

        if self.schema == 2:

            self.assertIsNone(
                self.publication.source_versions
            )

        self.destination = (
            self.manager.update_directory
            / self.publication.package.filename
        )

        self.build()

    def run_cycle(self):

        result = self.director.run_cycle(
            authorized=True
        )

        print(
            "CYCLE",
            self.target,
            result.status,
            result.reason,
        )

        self.assertNotEqual(
            result.status,
            cycle.CYCLE_ERROR,
            result.reason,
        )

        return result

    def advance(self, seconds=60):

        self.timestamp += seconds

    def assert_native_empty(self):

        self.assertEqual(
            list(
                self.manager.update_directory.iterdir()
            ),
            [],
        )

    def read_journal(self):

        with self.manager.locked():

            return self.director.journal.read()

    def prepare(self):

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            prepare.PREPARED_DOWNLOADED,
        )

        self.assertEqual(
            self.read_journal()["phase"],
            tx.VERIFIED,
        )

        self.assert_native_empty()

        self.assertEqual(
            self.calls, []
        )

    def stage(self):

        self.advance()

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            install.REBOOT_REQUEST_ACCEPTED,
        )

        self.assertEqual(
            self.read_journal()["phase"],
            tx.REBOOT_PENDING,
        )

        self.assertTrue(
            self.destination.is_file()
        )

        self.assertEqual(
            self.calls,
            ["SIMULATED_REBOOT"],
        )

        self.assertFalse(
            self.library.locked()
        )

        self.assertFalse(
            self.pvr.locked()
        )

    def simulate_native_install(
        self, corrupt=False
    ):

        self.assertTrue(
            self.destination.is_relative_to(
                self.lab.base
            )
        )

        with tarfile.open(
            self.destination,
            mode="r:",
        ) as archive:

            for member in archive:

                if member.name.endswith(
                    "/target/KERNEL"
                ):

                    self.kernel.write_bytes(
                        archive.extractfile(
                            member
                        ).read()
                    )

                elif member.name.endswith(
                    "/target/SYSTEM"
                ):

                    self.system.write_bytes(
                        archive.extractfile(
                            member
                        ).read()
                    )

        self.assertTrue(
            self.kernel.is_file()
        )

        self.assertTrue(
            self.system.is_file()
        )

        if corrupt:

            raw = self.system.read_bytes()

            self.system.write_bytes(
                bytes([raw[0] ^ 1]) + raw[1:]
            )

        self.installed = post.InstalledIdentity(
            distribution="coreelec",
            target=self.publication.target,
            device=self.publication.device,
            libreelec_arch=self.publication.target,
            version_id=self.publication.version,
            version_text=(
                self.publication.version
                + "-Omega_devel_"
                + self.publication.build
            ),
            build_id=self.publication.build_id,
        )

        self.identity = (
            self.publication.identity
        )

        # Simula que el instalador nativo ha
        # consumido exclusivamente nuestro TAR.

        self.destination.unlink()

        self.assert_native_empty()

    def recover_after_boot(self, corrupt=False):

        self.simulate_native_install(
            corrupt=corrupt
        )

        self.lab.set_mode("failed")

        before = len(
            self.remote_calls
        )

        old = self.director

        # No conservar el coordinador anterior.

        with patch.object(
            tx,
            "read_boot_id",
            return_value=str(uuid.uuid4()),
        ):

            self.build(
                initialize=False
            )

            self.assertIsNot(
                self.director, old
            )

            result = self.run_cycle()

        self.assertEqual(
            len(self.remote_calls),
            before,
            "RECOVERY_MUST_NOT_USE_NETWORK",
        )

        self.assertEqual(
            self.calls,
            ["SIMULATED_REBOOT"],
        )

        return result

    def complete(self, target):

        self.initialize(target)

        self.prepare()

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_INTERVAL,
        )

        self.stage()

        before = len(
            self.remote_calls
        )

        self.advance(21600)

        self.assertEqual(
            self.run_cycle().status,
            resume.WAITING_REBOOT,
        )

        self.assertEqual(
            len(self.remote_calls),
            before,
        )

        result = self.recover_after_boot()

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            result.reason,
            tx.COMPLETED,
        )

        self.assertFalse(
            self.director.journal.path.exists()
        )

        self.assertEqual(
            self.health_calls,
            1,
        )

        self.assert_native_empty()

        with self.manager.locked():

            self.assertFalse(
                self.director.journal.registry.package_blocked(
                    self.publication.package.sha256
                )
            )

        # GitHub vuelve a estar disponible.
        # El firmware instalado no debe reinstalarse.

        self.lab.set_mode("normal")

        self.advance()

        self.assertEqual(
            self.run_cycle().status,
            "UP_TO_DATE",
        )

        self.assertEqual(
            self.calls,
            ["SIMULATED_REBOOT"],
        )

        self.assert_native_empty()

    def configure_schema2(
        self,
        source="21.0",
        addon_version="2.3.20",
    ):

        self.schema = 2

        self.addon_version = addon_version

        self.identity = version.FirmwareIdentity(
            source
        )

    def assert_schema2_cleanup(self):

        self.assertFalse(
            self.director.journal.path.exists()
        )

        self.assert_native_empty()

        self.assertEqual(
            list(self.manager.workspace.iterdir()),
            [],
            "SCHEMA2_CANDIDATE_NOT_CLEANED",
        )

        with self.manager.locked():

            registry = (
                self.director.journal.registry.read()
            )

            self.assertEqual(
                registry["highest_sequence"],
                self.publication.release_sequence,
            )

            self.assertFalse(
                self.director.journal.registry.package_blocked(
                    self.publication.package.sha256
                )
            )

    def test_schema2_complete_ng_21_0(self):

        self.configure_schema2("21.0")

        self.complete(NG)

        self.assert_schema2_cleanup()

    def test_schema2_complete_ne_21_1(self):

        self.configure_schema2("21.1")

        self.complete(NE)

        self.assert_schema2_cleanup()

    def test_schema2_complete_ng_21_2_3(self):

        self.configure_schema2("21.2.3")

        self.complete(NG)

        self.assert_schema2_cleanup()

    def test_schema2_complete_ne_21_2_4(self):

        self.configure_schema2("21.2.4")

        self.complete(NE)

        self.assert_schema2_cleanup()

    def test_schema2_old_director_blocked(self):

        self.configure_schema2(
            source="21.0",
            addon_version="2.3.19",
        )

        self.initialize(NG)

        self.assertEqual(
            self.run_cycle().status,
            "DIRECTOR_UPDATE_REQUIRED",
        )

        self.assertFalse(
            self.director.journal.path.exists()
        )

        self.assert_native_empty()

        self.assertEqual(
            list(self.manager.workspace.iterdir()),
            [],
        )

        self.assertEqual(self.calls, [])

    def test_schema2_converges_from_higher_local_version(self):
        self.configure_schema2("21.99")
        self.initialize(NE)
        self.assertEqual(self.run_cycle().status, "PREPARED_DOWNLOADED")
        self.assertEqual(self.read_journal()["phase"], tx.VERIFIED)
        self.assert_native_empty()


    def test_replacement_initializes_while_old_dialog_is_open(self):
        self.configure_schema2("21.2.1")
        self.initialize(NG)
        self.prepare()
        self.advance()
        original = self.director
        original_manager = self.manager
        inspected = []

        def dialog(_):
            self.assertFalse(self.library.locked())
            self.assertFalse(self.pvr.locked())
            replacement_manager = storage.FirmwareWorkspace(
                original_manager.root, original_manager.update_directory, laboratory=True,
            )
            try:
                self.manager = replacement_manager
                self.build(initialize=False)
                inspected.append(self.run_cycle().status)
            finally:
                self.director = original
                self.manager = original_manager
            self.abort = True
            return prompt.REBOOT_NOW

        original.installer.ui = Mock()
        original.installer.ui.offer_reboot.side_effect = dialog
        self.assertEqual(self.run_cycle().status, cycle.DEFERRED_ABORT)
        self.assertEqual(inspected, [resume.WAITING_REBOOT])
        self.assertTrue(self.destination.is_file())
        self.assertEqual(self.read_journal()["phase"], tx.STAGED)
        self.assertEqual(self.calls, [])

    def test_affirmative_dialog_cannot_reboot_after_publication_is_withdrawn(self):
        self.configure_schema2()
        self.initialize(NE)
        self.prepare()
        self.advance()

        def dialogue(_):
            self.revoke()
            return prompt.REBOOT_NOW

        self.director.installer.ui = Mock()
        self.director.installer.ui.offer_reboot.side_effect = dialogue
        self.assertEqual(self.run_cycle().status, "RELEASE_SUPERSEDED")
        self.assertEqual(self.calls, [])
        self.assert_native_empty()

    def test_flock_contention_is_recoverable(self):
        self.initialize()
        other = storage.FirmwareWorkspace(
            self.manager.root, self.manager.update_directory, laboratory=True,
        )
        with other.locked():
            self.assertEqual(self.run_cycle().status, "FIRMWARE_LOCK_BUSY")
        self.assertEqual(self.run_cycle().status, "PREPARED_DOWNLOADED")

    def test_schema2_revocation_before_handoff(self):

        self.configure_schema2("21.0")

        self.test_revocation_before_handoff()

    def test_schema2_invalid_signature(self):

        self.configure_schema2("21.1")

        self.test_invalid_signature_blocks_cycle()

    def test_schema2_corrupted_installed_system(self):

        self.configure_schema2("21.2.3")

        self.test_corrupted_installed_system()

    def test_complete_ng(self):

        self.complete(NG)

    def test_complete_ne(self):

        self.complete(NE)

    def test_activity_defers_installation(self):

        self.initialize()

        self.prepare()

        self.activity_status = (
            activity.DEFERRED_USER_ACTIVITY
        )

        self.advance()

        result = self.run_cycle()

        self.assertTrue(
            result.status.startswith("DEFERRED"),
            result.status,
        )

        self.assertEqual(
            self.read_journal()["phase"],
            tx.VERIFIED,
        )

        self.assert_native_empty()

        self.assertEqual(
            self.calls, []
        )

        self.activity_status = activity.IDLE

        self.stage()

    def test_disabled_publication(self):

        self.initialize(
            enabled=False
        )

        self.run_cycle()

        self.assertFalse(
            self.director.journal.path.exists()
        )

        self.assert_native_empty()

        self.assertEqual(
            self.calls, []
        )

        self.assertEqual(
            len(self.remote_calls),
            1,
        )

        self.assertNotIn(
            "releases/download",
            " ".join(self.lab.routes),
        )

    def revoke(self):

        data = json.loads(
            self.lab.raw_manifest
        )

        data["release_sequence"] = 3
        data["enabled"] = False

        raw = encode(data)

        raw_path = (
            self.lab.base / "revoked.json"
        )

        sig_path = (
            self.lab.base / "revoked.sig"
        )

        raw_path.write_bytes(raw)

        self.lab.fixture.openssl(
            "pkeyutl",
            "-sign",
            "-inkey",
            str(self.lab.fixture.private),
            "-rawin",
            "-in", str(raw_path),
            "-out", str(sig_path),
        )

        envelope = github.encode_publication(
            raw,
            sig_path.read_bytes(),
        )

        self.lab.metadata_path.write_bytes(
            envelope
        )

    def test_revocation_before_handoff(self):

        self.initialize()

        self.prepare()

        self.revoke()

        self.advance()

        result = self.run_cycle()

        self.assertEqual(
            result.status,
            "RELEASE_SUPERSEDED",
        )

        self.assertEqual(
            self.read_journal()["phase"],
            tx.BLOCKED,
        )

        self.assert_native_empty()

        self.assertEqual(
            self.calls, []
        )

    def test_corrupted_installed_system(self):

        self.initialize()

        self.prepare()

        self.stage()

        result = self.recover_after_boot(
            corrupt=True
        )

        self.assertEqual(
            result.status,
            resume.TRANSACTION_ARCHIVED,
        )

        self.assertEqual(
            result.reason,
            tx.FAILED,
        )

        with self.manager.locked():

            self.assertTrue(
                self.director.journal.registry.package_blocked(
                    self.publication.package.sha256
                )
            )

        self.assertFalse(
            self.director.journal.path.exists()
        )

    def test_invalid_signature_blocks_cycle(self):

        self.initialize()

        self.lab.metadata_path.write_bytes(
            github.encode_publication(
                self.lab.raw_manifest,
                b"x" * 64,
            )
        )

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_REMOTE,
        )

        self.assertFalse(
            self.director.journal.path.exists()
        )

        self.assert_native_empty()

        self.assertEqual(
            self.calls, []
        )

    def test_abort_blocks_discovery(self):

        self.initialize()

        self.abort = True

        self.assertEqual(
            self.run_cycle().status,
            cycle.DEFERRED_ABORT,
        )

        self.assertEqual(
            self.remote_calls, []
        )

        self.assert_native_empty()

    def test_unknown_native_content_preserved(self):

        self.initialize()

        marker = (
            self.manager.update_directory
            / "unknown.tar"
        )

        marker.write_bytes(
            b"preserve"
        )

        result = self.director.run_cycle(
            authorized=True
        )

        self.assertEqual(
            result.status,
            cycle.CYCLE_ERROR,
        )

        self.assertEqual(
            marker.read_bytes(),
            b"preserve",
        )

        self.assertEqual(
            self.calls, []
        )

        self.assertEqual(
            self.remote_calls, []
        )


if __name__ == "__main__":
    unittest.main()
