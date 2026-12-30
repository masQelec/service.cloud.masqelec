# -*- coding: utf-8 -*-

import json
import tempfile
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lib import firmware_environment as env
from lib import firmware_policy as policy
from lib import firmware_reboot as reboot
from lib import firmware_storage as storage


def os_release(
    target="Amlogic-ng.arm",
    device="Amlogic-ng",
    version_id="21.3",
    version_text="21.3-Omega_devel_20261202173411",
):

    return "\n".join((
        'ID="coreelec"',
        'COREELEC_ARCH="' + target + '"',
        'COREELEC_DEVICE="' + device + '"',
        'LIBREELEC_ARCH="' + target + '"',
        'VERSION_ID="' + version_id + '"',
        'VERSION="' + version_text + '"',
        'BUILD_ID="' + "a" * 40 + '"',
    )) + "\n"


class FirmwareEnvironmentTests(unittest.TestCase):

    def environment(self, **overrides):

        callbacks = {
            "rpc_call": lambda _: json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "result": "pong",
            }),
            "condition_visible": lambda _: False,
            "idle_seconds": lambda: 600,
            "addon_version": lambda: "2.3.11",
            "api_get": lambda _: (
                True, 200, {"version": "test"}, ""
            ),
            "abort_requested": lambda: False,
            "identity_reader": lambda: (
                env.parse_installed_identity(
                    os_release()
                )
            ),
            "reboot_reader": SimpleNamespace(
                decision=lambda: reboot.RebootDecision(
                    reboot.READY
                )
            ),
        }

        callbacks.update(overrides)

        return env.FirmwareEnvironment(
            **callbacks
        )

    def test_ng_platform(self):

        identity = env.parse_installed_identity(
            os_release()
        )

        self.assertEqual(
            identity.target,
            "Amlogic-ng.arm",
        )

    def test_ne_platform(self):

        identity = env.parse_installed_identity(
            os_release(
                target="Amlogic-ne.aarch64",
                device="Amlogic-ne",
            )
        )

        self.assertEqual(
            identity.target,
            "Amlogic-ne.aarch64",
        )

    def test_unknown_platform_rejected(self):

        with self.assertRaises(ValueError):

            env.parse_installed_identity(
                os_release(
                    target="Unsupported.arm",
                    device="Unsupported",
                )
            )

    def test_conflicting_device_rejected(self):

        with self.assertRaises(
            env.FirmwareEnvironmentError
        ):

            env.parse_installed_identity(
                os_release(device="Amlogic-ne")
            )

    def test_conflicting_architecture_rejected(self):

        text = os_release().replace(
            'LIBREELEC_ARCH="Amlogic-ng.arm"',
            'LIBREELEC_ARCH="Amlogic-ne.aarch64"',
        )

        with self.assertRaises(
            env.FirmwareEnvironmentError
        ):

            env.parse_installed_identity(text)

    def test_identity_without_build_id(self):

        text = os_release().split(
            "BUILD_ID="
        )[0]

        installed = env.parse_installed_identity(text)
        self.assertIsNone(installed.build_id)
        self.assertEqual(installed.target, "Amlogic-ng.arm")

    def test_redundant_architecture_and_version_fields_are_optional(self):
        installed = env.parse_installed_identity(
            "COREELEC_DEVICE=Amlogic-ng\nVERSION=21.2.1-Omega_devel_20250720225136\n"
        )
        self.assertEqual(installed.target, "Amlogic-ng.arm")
        self.assertIsNone(installed.distribution)
        self.assertEqual(env.local_firmware_identity(installed).build, "20250720225136")

    def test_invalid_build_rejected(self):

        text = os_release().replace(
            "a" * 40, "invalid"
        )

        with self.assertRaises(
            env.FirmwareEnvironmentError
        ):

            env.parse_installed_identity(text)

    def test_version_conflict_rejected(self):

        with self.assertRaises(ValueError):

            env.parse_installed_identity(
                os_release(version_id="21.2.5")
            )

    def test_generation_belongs_to_director(self):

        adapter = self.environment(
            identity_reader=lambda: (
                env.parse_installed_identity(
                    os_release(
                        version_id="20.5",
                        version_text="20.5",
                    )
                )
            ),
        )

        self.assertEqual(
            adapter.route().generation,
            policy.FIRMWARE_GENERATION,
        )

        self.assertEqual(
            adapter.local_identity().version,
            "20.5",
        )

    def test_local_build(self):

        adapter = self.environment()

        self.assertEqual(
            adapter.local_identity().build,
            "20261202173411",
        )

    def test_valid_addon_version(self):

        self.assertEqual(
            self.environment().addon_version(),
            "2.3.11",
        )

    def test_invalid_addon_version(self):

        with self.assertRaises(ValueError):

            self.environment(
                addon_version=lambda: "invalid"
            ).addon_version()

    def test_flash_space(self):

        with tempfile.TemporaryDirectory() as name:

            directory = Path(name)

            (directory / "kernel.img").write_bytes(
                b"k" * 100
            )

            (directory / "SYSTEM").write_bytes(
                b"s" * 200
            )

            publication = SimpleNamespace(
                package=SimpleNamespace(
                    kernel_bytes=150,
                    system_bytes=300,
                ),
            )

            with patch.object(
                storage,
                "available_bytes",
                return_value=1024**3,
            ):

                result = env.flash_space(
                    publication,
                    flash=directory,
                )

            self.assertEqual(
                result.required_bytes,
                storage.FLASH_RESERVE_BYTES + 150,
            )

            self.assertTrue(result.allowed)

    def test_symlink_component_rejected(self):

        with tempfile.TemporaryDirectory() as name:

            directory = Path(name)

            real = directory / "real"

            real.write_bytes(b"test")

            linked = directory / "KERNEL"

            linked.symlink_to(real)

            with self.assertRaises(
                env.FirmwareEnvironmentError
            ):

                env.component_size(linked)

    def test_kodi_ping(self):

        self.assertTrue(
            env.kodi_responding(
                self.environment().rpc_call
            )
        )

    def test_kodi_error_response(self):

        self.assertFalse(
            env.kodi_responding(
                lambda _: '{"error":{}}'
            )
        )

    def test_tvheadend_api_success(self):

        self.assertTrue(
            env.tvheadend_responding(
                self.environment().api_get
            )
        )

    def test_tvheadend_api_relative_path(self):
        from unittest.mock import Mock
        api = Mock(return_value=(True, 200, {"version": "test"}, ""))
        self.assertTrue(env.tvheadend_responding(api))
        api.assert_called_once_with("serverinfo")

    def test_tvheadend_api_failure(self):

        self.assertFalse(
            env.tvheadend_responding(
                lambda _: (
                    False, 503, None, ""
                )
            )
        )

    def test_services_health(self):

        adapter = self.environment()

        self.assertTrue(
            env.essential_services_healthy(
                adapter.rpc_call,
                adapter.api_get,
                service_active=lambda _: True,
            )
        )

    def test_unhealthy_service(self):

        adapter = self.environment()

        self.assertFalse(
            env.essential_services_healthy(
                adapter.rpc_call,
                adapter.api_get,
                service_active=lambda _: False,
            )
        )

    def test_reboot_readiness(self):

        self.assertTrue(
            self.environment().check_reboot().allowed
        )

    def test_invalid_reboot_response(self):

        adapter = self.environment(
            reboot_reader=SimpleNamespace(
                decision=lambda: True
            )
        )

        self.assertEqual(
            adapter.check_reboot().status,
            reboot.UNAVAILABLE,
        )

    def test_transport_configuration(self):

        from lib import firmware_transport as transport
        from lib import firmware_github as github

        provider = (
            self.environment()
            .laboratory_transport()
        )

        self.assertIs(
            type(provider),
            transport.GitHubTransport,
        )

        self.assertTrue(provider.laboratory)

        self.assertIsInstance(
            provider,
            transport.ProcessTransport,
        )

        self.assertNotIsInstance(
            provider,
            transport.RcloneTransport,
        )

        self.assertFalse(
            hasattr(provider, "config")
        )

        self.assertFalse(
            hasattr(env, "RCLONE_CONFIG")
        )

        self.assertEqual(
            provider.binary,
            transport.PYTHON_BINARY,
        )

        command = provider.transfer_command(
            github.publication_url(
                "Amlogic-ng.arm"
            ),
            "/tmp/firmware-test",
            4096,
        )

        self.assertEqual(command[1], "-I")
        self.assertEqual(command[-1], "4096")

        self.assertNotIn("--config", command)

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                env.FirmwareEnvironmentError
            ):

                self.environment()



    def test_build_id_preserved(self):

        values = env.parse_identity_fields(
            os_release()
        )

        self.assertEqual(
            values["BUILD_ID"],
            "a" * 40,
        )

    def test_duplicate_build_id_rejected(self):

        text = (
            os_release()
            + 'BUILD_ID="' + "b" * 40 + '"\\n'
        )

        with self.assertRaisesRegex(
            env.FirmwareEnvironmentError,
            "DUPLICATE_OS_RELEASE_FIELD_BUILD_ID",
        ):

            env.parse_installed_identity(text)

    def test_duplicate_platform_rejected(self):

        text = (
            os_release()
            + 'COREELEC_ARCH="Amlogic-ne.aarch64"\\n'
        )

        with self.assertRaisesRegex(
            env.FirmwareEnvironmentError,
            "DUPLICATE_OS_RELEASE_FIELD_COREELEC_ARCH",
        ):

            env.parse_installed_identity(text)

    def test_unquoted_identity_fields(self):

        text = os_release().replace('"', "")

        identity = env.parse_installed_identity(
            text
        )

        self.assertEqual(
            identity.target,
            "Amlogic-ng.arm",
        )

    def test_unknown_fields_ignored(self):

        text = (
            os_release()
            + 'PRETTY_NAME="CoreELEC Omega"\\n'
            + 'HOME_URL="https://coreelec.org"\\n'
        )

        identity = env.parse_installed_identity(
            text
        )

        self.assertEqual(
            identity.build_id,
            "a" * 40,
        )

    def test_shell_expansion_rejected(self):

        text = os_release().replace(
            "a" * 40,
            "$(echo invalid)",
        )

        with self.assertRaisesRegex(
            env.FirmwareEnvironmentError,
            "INVALID_OS_RELEASE_VALUE_BUILD_ID",
        ):

            env.parse_installed_identity(text)

    def test_unterminated_quote_rejected(self):

        text = os_release().replace(
            'ID="coreelec"',
            'ID="coreelec',
        )

        with self.assertRaisesRegex(
            env.FirmwareEnvironmentError,
            "INVALID_OS_RELEASE_QUOTING_ID",
        ):

            env.parse_installed_identity(text)

    def test_nul_character_rejected(self):

        with self.assertRaisesRegex(
            env.FirmwareEnvironmentError,
            "INVALID_OS_RELEASE_NUL",
        ):

            env.parse_installed_identity(
                os_release() + "\\x00"
            )



    def test_installed_component_names(self):

        self.assertEqual(
            env.KERNEL,
            Path("/flash/kernel.img"),
        )

        self.assertEqual(
            env.SYSTEM,
            Path("/flash/SYSTEM"),
        )

    def test_archive_kernel_name_not_used_as_installed(self):

        with tempfile.TemporaryDirectory() as name:

            directory = Path(name)

            (directory / "KERNEL").write_bytes(
                b"wrong installed filename"
            )

            (directory / "SYSTEM").write_bytes(
                b"system"
            )

            publication = SimpleNamespace(
                package=SimpleNamespace(
                    kernel_bytes=100,
                    system_bytes=200,
                ),
            )

            with self.assertRaises(FileNotFoundError):

                env.flash_space(
                    publication,
                    flash=directory,
                )


if __name__ == "__main__":
    unittest.main()
