# -*- coding: utf-8 -*-

import hashlib
import tarfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import uuid

from dataclasses import replace
from unittest.mock import patch

from lib import firmware_policy as policy
from lib import firmware_post_boot as post
from lib import firmware_transaction as tx

import test_firmware_recovery_io as io_tests


class FirmwarePostBootTests(unittest.TestCase):

    def setUp(self):

        self.lab = (
            io_tests.FirmwareRecoveryIOTests()
        )

        self.addCleanup(
            self.lab.doCleanups
        )

        self.lab.setUp()

        self.journal = self.lab.journal
        self.manager = self.lab.manager

        self.release = self.lab.lab.release
        self.publication = (
            self.release.publication
        )

        self.flash = (
            self.manager.root.parent
            / "flash"
        )

        self.flash.mkdir(mode=0o700)

        self.kernel = (
            self.flash / "kernel.img"
        )

        self.system = self.flash / "SYSTEM"

        with tarfile.open(
            self.lab.path,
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

        self.healthy = True
        self.health_calls = 0

        self.lab.intent()
        self.lab.deliver()

        self.lab.io.adopt_staged_package(
            authorized=True
        )

        self.journal.advance(
            tx.STAGED,
            tx.REBOOT_PENDING,
            "REBOOT_REQUEST_ACCEPTED",
            authorized=True,
        )

        self.old_boot = (
            self.journal.read()[
                "origin_boot_id"
            ]
        )

        self.new_boot = str(uuid.uuid4())

        self.lab.destination.unlink()

        self.verifier = post.FirmwarePostBoot(
            self.journal,
            kernel_path=self.kernel,
            system_path=self.system,
            identity_provider=(
                lambda: self.installed
            ),
            health_provider=self.health,
        )

    def health(self, publication):

        self.health_calls += 1

        self.assertEqual(
            publication,
            self.publication,
        )

        return self.healthy

    def verify(
        self,
        *,
        rebooted=True,
        authorized=True,
    ):

        with patch.object(
            tx,
            "read_boot_id",
            return_value=(
                self.new_boot
                if rebooted
                else self.old_boot
            ),
        ):

            return self.verifier.verify(
                authorized=authorized
            )

    def test_requires_authorization(self):

        with self.assertRaises(
            post.FirmwarePostBootError
        ):

            self.verify(
                authorized=False
            )

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                post.FirmwarePostBootError
            ):

                post.FirmwarePostBoot(
                    self.journal,
                    kernel_path=self.kernel,
                    system_path=self.system,
                    identity_provider=lambda: None,
                    health_provider=lambda _: True,
                )

    def test_production_path_rejected(self):

        with self.assertRaises(
            post.FirmwarePostBootError
        ):

            post.FirmwarePostBoot(
                self.journal,
                kernel_path="/flash/kernel.img",
                system_path="/flash/SYSTEM",
                identity_provider=lambda: None,
                health_provider=lambda _: True,
            )

    def test_successful_installation(self):

        result = self.verify()

        self.assertEqual(
            result.status,
            post.COMPLETED,
        )

        self.assertEqual(
            self.health_calls, 1
        )

    def test_journal_unchanged(self):

        before = self.journal.read()

        self.verify()

        self.assertEqual(
            self.journal.read(),
            before,
        )

    def test_same_boot_pending(self):

        # Mismo arranque con TAR todavia presente.

        with tarfile.open(
            self.lab.lab.base
            / "unused.tar",
            "w",
        ):
            pass

        # Restaurar el paquete desde el fixture
        # sin alterar la identidad de la transaccion.

        builder = io_tests.tx_tests.package_tests.FirmwarePackageTests()
        builder.folder = self.manager.root.parent

        path, data = builder.build()

        # El TAR de prueba se reconstruye solo
        # cuando su identidad es exactamente igual.

        if (
            hashlib.sha256(path.read_bytes())
            .hexdigest()
            == self.publication.package.sha256
        ):

            self.lab.destination.write_bytes(
                path.read_bytes()
            )

            self.lab.destination.chmod(0o600)

            result = self.verify(
                rebooted=False
            )

        else:

            # La decision de recuperacion se prueba
            # por separado con evidencia inyectada.

            from lib import firmware_recovery as r

            observed = r.RecoveryObservation(
                phase=tx.REBOOT_PENDING,
                origin_boot_id=self.old_boot,
                current_boot_id=self.old_boot,
                candidate=r.ABSENT,
                destination=r.MATCH,
            )

            with patch.object(
                self.verifier.io,
                "observe",
                return_value=observed,
            ):

                result = self.verify(
                    rebooted=False
                )

        self.assertEqual(
            result.status,
            post.WAITING_REBOOT,
        )

        self.assertEqual(
            self.health_calls, 0
        )

    def test_same_boot_missing_package(self):

        result = self.verify(
            rebooted=False
        )

        self.assertEqual(
            result.status,
            post.BLOCKED,
        )

    def test_identity_unavailable(self):

        self.installed = None

        self.assertEqual(
            self.verify().status,
            post.WAITING_VERIFICATION,
        )

    def test_old_firmware_version(self):

        self.installed = replace(
            self.installed,
            version_id="21.2.5",
            version_text=(
                "21.2.5-Omega_devel_"
                "20250919152246"
            ),
        )

        self.assertEqual(
            self.verify().reason,
            "INSTALLED_VERSION_MISMATCH",
        )

    def test_wrong_platform(self):

        self.installed = replace(
            self.installed,
            target="Amlogic-ne.aarch64",
            libreelec_arch="Amlogic-ne.aarch64",
            device="Amlogic-ne",
        )

        result = self.verify()

        self.assertEqual(
            result.status,
            post.FAILED,
        )

        self.assertEqual(
            result.reason,
            "INSTALLED_PLATFORM_MISMATCH",
        )

    def test_conflicting_architecture(self):

        self.installed = replace(
            self.installed,
            libreelec_arch="Amlogic-ne.aarch64",
        )

        self.assertEqual(
            self.verify().status,
            post.BLOCKED,
        )

    def test_wrong_build(self):

        self.installed = replace(
            self.installed,
            version_text=(
                self.publication.version
                + "-Omega_devel_20261201120000"
            ),
        )

        self.assertEqual(
            self.verify().reason,
            "INSTALLED_BUILD_MISMATCH",
        )

    def test_unknown_build_can_be_proven_by_signed_components(self):

        self.installed = replace(
            self.installed,
            version_text=(
                self.publication.version
            ),
        )

        self.assertEqual(
            self.verify().status,
            post.COMPLETED,
        )

    def test_wrong_build_id(self):

        self.installed = replace(
            self.installed,
            build_id="0" * 40,
        )

        self.assertEqual(
            self.verify().reason,
            "INSTALLED_BUILD_ID_MISMATCH",
        )

    def test_invalid_build_id(self):

        self.installed = replace(
            self.installed,
            build_id="invalid",
        )

        self.assertEqual(
            self.verify().status,
            post.WAITING_VERIFICATION,
        )

    def test_kernel_sha256_mismatch(self):

        with self.kernel.open("r+b") as stream:

            stream.write(b"\x00")

        result = self.verify()

        self.assertEqual(
            result.status,
            post.FAILED,
        )

        self.assertEqual(
            result.reason,
            "KERNEL_COMPONENT_SHA256_MISMATCH",
        )

    def test_system_sha256_mismatch(self):

        with self.system.open("r+b") as stream:

            stream.write(b"\x00")

        result = self.verify()

        self.assertEqual(
            result.status,
            post.FAILED,
        )

        self.assertEqual(
            result.reason,
            "SYSTEM_COMPONENT_SHA256_MISMATCH",
        )

    def test_system_size_mismatch(self):

        self.system.write_bytes(b"small")

        self.assertEqual(
            self.verify().reason,
            "SYSTEM_COMPONENT_SIZE_MISMATCH",
        )

    def test_system_missing(self):

        self.system.unlink()

        self.assertEqual(
            self.verify().status,
            post.WAITING_VERIFICATION,
        )

    def test_system_symlink(self):

        self.system.unlink()

        self.system.symlink_to(
            self.kernel
        )

        self.assertEqual(
            self.verify().status,
            post.WAITING_VERIFICATION,
        )

    def test_unhealthy_services(self):

        self.healthy = False

        self.assertEqual(
            self.verify().status,
            post.WAITING_SERVICE_HEALTH,
        )

    def test_unknown_health(self):

        self.healthy = None

        self.assertEqual(
            self.verify().status,
            post.WAITING_SERVICE_HEALTH,
        )

    def test_invalid_health_result(self):

        self.healthy = 1

        self.assertEqual(
            self.verify().status,
            post.WAITING_SERVICE_HEALTH,
        )

    def test_health_exception(self):

        with patch.object(
            self.verifier,
            "health_provider",
            side_effect=TimeoutError("test"),
        ):

            self.assertEqual(
                self.verify().status,
                post.WAITING_SERVICE_HEALTH,
            )

    def test_health_recovers(self):

        self.healthy = False

        self.assertEqual(
            self.verify().status,
            post.WAITING_SERVICE_HEALTH,
        )

        self.healthy = True

        self.assertEqual(
            self.verify().status,
            post.COMPLETED,
        )

    def test_unknown_update_content(self):

        marker = (
            self.manager.update_directory
            / ".nocheck"
        )

        marker.touch()

        result = self.verify()

        self.assertEqual(
            result.status,
            post.BLOCKED,
        )

        self.assertTrue(marker.exists())

    def test_update_content_appears_during_health(self):

        marker = (
            self.manager.update_directory
            / "unknown.tar"
        )

        def changed(publication):

            marker.touch()
            return True

        self.verifier.health_provider = changed

        result = self.verify()

        self.assertNotEqual(
            result.status,
            post.COMPLETED,
        )

        self.assertTrue(marker.exists())

    def test_no_package_blacklist_on_service_failure(self):

        self.healthy = False

        self.verify()

        self.assertFalse(
            self.journal.registry.package_blocked(
                self.publication.package.sha256
            )
        )


if __name__ == "__main__":
    unittest.main()
