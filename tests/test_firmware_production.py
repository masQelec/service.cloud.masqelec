# -*- coding: utf-8 -*-

import threading
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from unittest.mock import Mock, patch

from lib import firmware_coordinator as coordinator
from lib import firmware_policy as policy
from lib import firmware_trust as trust


class FirmwareProductionTests(unittest.TestCase):

    def build(self):

        return coordinator.build_production_cycle(
            Mock(),
            library_lock=threading.Lock(),
            pvr_lock=threading.Lock(),
        )

    def test_disabled_factory_no_key_access(self):

        with patch.object(
            trust,
            "load_trusted_public_key",
        ) as key:

            with self.assertRaisesRegex(
                coordinator.FirmwareCoordinatorError,
                "PRODUCTION_COORDINATOR_DISABLED",
            ):

                self.build()

            key.assert_not_called()

    def test_missing_trust_prevents_workspace_access(self):

        from unittest.mock import patch
        from lib import firmware_trust as trust_context

        with patch.object(
            trust_context,
            'TRUSTED_KEY_SHA256',
            None,
        ):
            with patch.object(
                policy,
                "RUNTIME_ENABLED",
                True,
            ), patch.object(
                coordinator.storage,
                "FirmwareWorkspace",
            ) as workspace:

                with self.assertRaises(
                    trust.FirmwareTrustError
                ):

                    self.build()

                workspace.assert_not_called()

    def test_bootstrap_required_before_workspace_access(self):

        from unittest.mock import patch
        from lib import firmware_bootstrap as trust_context

        with patch.object(
            trust_context,
            'BOOTSTRAP_SHA256',
            {},
        ):
            env = Mock()

            env.target.return_value = "Amlogic-ng.arm"

            with patch.object(
                policy,
                "RUNTIME_ENABLED",
                True,
            ), patch.object(
                trust,
                "load_trusted_public_key",
                return_value=b"test-key",
            ), patch.object(
                coordinator.environment,
                "from_kodi",
                return_value=env,
            ), patch.object(
                coordinator.storage,
                "FirmwareWorkspace",
            ) as workspace:

                with self.assertRaises(
                    coordinator.bootstrap.FirmwareBootstrapError
                ):

                    self.build()

                workspace.assert_not_called()


class FirmwareProductionFactoryTests(unittest.TestCase):

    def check_factory(self, target):

        from lib import firmware_bootstrap as bootstrap
        from lib import firmware_storage as storage
        from lib import firmware_transport as transport
        from lib import firmware_environment as environment

        monitor = Mock()

        library_lock = threading.Lock()
        pvr_lock = threading.Lock()

        public = trust.load_trusted_public_key()

        initial = bootstrap.load_bootstrap(
            target, public
        )

        env = Mock()
        env.target.return_value = target

        with (
            patch.dict("sys.modules", {"xbmc": Mock(), "xbmcgui": Mock(), "xbmcaddon": Mock(), "xbmcvfs": Mock()}),
            patch.object(
                policy, "RUNTIME_ENABLED", True
            ),
            patch.object(
                environment, "from_kodi",
                return_value=env
            ) as from_kodi,
            patch.object(
                storage, "FirmwareWorkspace"
            ) as workspace,
            patch.object(
                transport, "GitHubTransport"
            ) as github_transport,
            patch.object(
                coordinator, "_build_cycle"
            ) as assemble,
        ):

            result = coordinator.build_production_cycle(
                monitor,
                library_lock=library_lock,
                pvr_lock=pvr_lock,
            )

            from_kodi.assert_called_once_with(
                monitor,
                laboratory=False,
            )

            workspace.assert_called_once_with(
                storage.PRODUCTION_ROOT,
                storage.PRODUCTION_UPDATE,
                laboratory=False,
            )

            workspace.return_value.initialize.assert_called_once_with()

            github_transport.assert_called_once_with(
                laboratory=False,
            )

            assemble.assert_called_once()

            context = assemble.call_args.kwargs

            self.assertIs(
                result, assemble.return_value
            )

            self.assertIs(
                context["laboratory"], False
            )

            self.assertEqual(
                context["target"], target
            )

            self.assertEqual(
                context["trusted_public_key"], public
            )

            self.assertEqual(
                context["production_bootstrap"], initial
            )

            self.assertFalse(
                initial.publication.enabled
            )

            self.assertEqual(
                initial.publication.release_sequence, 1
            )

            self.assertIs(
                context["initialize_registry"], False
            )

            self.assertIs(
                context["production_reboot"], True
            )

            self.assertIs(
                context["manager"],
                workspace.return_value,
            )

            self.assertIs(
                context["transport_provider"],
                github_transport.return_value,
            )

            self.assertIs(
                context["library_lock"], library_lock
            )

            self.assertIs(
                context["pvr_lock"], pvr_lock
            )

            self.assertEqual(
                context["kernel_path"], environment.KERNEL
            )

            self.assertEqual(
                context["system_path"], environment.SYSTEM
            )

            providers = {
                "identity_provider": "local_identity",
                "installed_identity_provider": "installed_identity",
                "addon_version_provider": "addon_version",
                "activity_check": "check_activity",
                "reboot_check": "check_reboot",
                "flash_check": "check_flash",
                "health_provider": "check_health",
                "abort_requested": "abort_requested",
                "simulated_reboot": "reboot_reader",
            }

            for name, attribute in providers.items():

                self.assertIs(
                    context[name],
                    getattr(env, attribute),
                    name,
                )

            env.reboot_reader.assert_not_called()

    def test_positive_ng_factory(self):

        self.check_factory("Amlogic-ng.arm")

    def test_positive_ne_factory(self):

        self.check_factory("Amlogic-ne.aarch64")

    def test_workspace_failure_blocks_assembly(self):

        env = Mock()
        env.target.return_value = "Amlogic-ng.arm"

        with (
            patch.object(
                policy, "RUNTIME_ENABLED", True
            ),
            patch.object(
                coordinator.environment,
                "from_kodi",
                return_value=env,
            ),
            patch.object(
                coordinator.storage,
                "FirmwareWorkspace",
            ) as workspace,
            patch.object(
                coordinator.transport,
                "GitHubTransport",
            ) as github_transport,
            patch.object(
                coordinator,
                "_build_cycle",
            ) as assemble,
        ):

            workspace.return_value.initialize.side_effect = (
                OSError("workspace unavailable")
            )

            with self.assertRaises(OSError):

                coordinator.build_production_cycle(
                    Mock(),
                    library_lock=threading.Lock(),
                    pvr_lock=threading.Lock(),
                )

            github_transport.assert_not_called()
            assemble.assert_not_called()
            env.reboot_reader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
