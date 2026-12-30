# -*- coding: utf-8 -*-

import ast
import threading
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
import xml.etree.ElementTree as ET

from pathlib import Path
from unittest.mock import Mock, patch

from lib import firmware_policy as policy
from lib import firmware_service as service
from lib import firmware_worker as worker


ADDON_ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class FirmwareServiceTests(unittest.TestCase):

    def setUp(self):

        self.monitor = Mock()

        self.monitor.abortRequested.return_value = False

        self.library_lock = threading.Lock()
        self.pvr_lock = threading.Lock()

        self.logger = Mock()
        self.factory = Mock()

    def create_worker(self):

        return service.create_firmware_worker(
            monitor=self.monitor,
            library_lock=self.library_lock,
            pvr_lock=self.pvr_lock,
            logger=self.logger,
            worker_factory=self.factory,
        )

    def build(self):

        return service.FirmwareService(
            monitor=self.monitor,
            library_lock=self.library_lock,
            pvr_lock=self.pvr_lock,
            logger=self.logger,
        )

    def test_disabled_no_worker_created(self):

        self.assertIsNone(
            self.create_worker()
        )

        self.factory.assert_not_called()

    def test_disabled_no_coordinator_access(self):

        with patch.object(
            service.coordinator,
            "build_production_cycle",
        ) as build:

            instance = self.build()

            self.assertEqual(
                instance.tick().status,
                worker.DISABLED,
            )

            build.assert_not_called()

    def test_enabled_creates_periodic_worker(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            result = self.create_worker()

        self.assertIs(
            result,
            self.factory.return_value,
        )

        args, kwargs = self.factory.call_args

        self.assertEqual(
            args[0],
            "periodic_firmware_tick",
        )

        self.assertTrue(callable(args[1]))

        self.assertIs(
            args[2],
            self.monitor,
        )

        self.assertEqual(
            kwargs["interval"],
            policy.INSTALL_CHECK_SECONDS,
        )

    def test_abort_blocks_worker_creation(self):

        self.monitor.abortRequested.return_value = True

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            self.assertIsNone(
                self.create_worker()
            )

        self.factory.assert_not_called()

    def test_existing_maintenance_locks_reused(self):

        instance = self.build()

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ), patch.object(
            service.coordinator,
            "build_production_cycle",
        ) as build:

            instance.build()

        build.assert_called_once_with(
            self.monitor,
            library_lock=self.library_lock,
            pvr_lock=self.pvr_lock,
        )

    def test_disabled_build_rejected(self):

        with self.assertRaises(
            service.FirmwareServiceError
        ):

            self.build().build()

    def test_identical_locks_rejected(self):

        with self.assertRaises(
            service.FirmwareServiceError
        ):

            service.FirmwareService(
                monitor=self.monitor,
                library_lock=self.library_lock,
                pvr_lock=self.library_lock,
                logger=self.logger,
            )

    def test_duplicate_log_suppressed(self):

        instance = self.build()

        with patch.object(
            instance.worker,
            "tick",
            return_value=worker.WorkerResult(
                "TEST_STATUS"
            ),
        ):

            instance.tick()
            instance.tick()

        self.logger.assert_called_once()

    def test_interval_log_suppressed(self):

        instance = self.build()

        with patch.object(
            instance.worker,
            "tick",
            return_value=worker.WorkerResult(
                worker.DEFERRED_INTERVAL
            ),
        ):

            instance.tick()

        self.logger.assert_not_called()

    def test_error_logged_as_warning(self):

        instance = self.build()

        with patch.object(
            instance.worker,
            "tick",
            return_value=worker.WorkerResult(
                worker.INITIALIZATION_FAILED,
                "RuntimeError",
            ),
        ):

            instance.tick()

        self.logger.assert_called_once_with(
            "Firmware. Falló la preparación del actualizador. Código de diagnóstico: RuntimeError.",
            "WARNING",
        )

    def test_service_no_legacy_updater_import(self):

        source = (
            ADDON_ROOT / "service.py"
        ).read_text()

        tree = ast.parse(source)

        self.assertFalse(any(
            isinstance(node, ast.ImportFrom)
            and node.module == "lib.updater"
            for node in ast.walk(tree)
        ))

        self.assertNotIn(
            "_update_system_wrapper",
            source,
        )

    def test_service_has_single_firmware_factory(self):

        tree = ast.parse(
            (
                ADDON_ROOT / "service.py"
            ).read_text()
        )

        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "create_firmware_worker"
        ]

        self.assertEqual(len(calls), 1)

    def test_user_update_setting_removed(self):

        tree = ET.parse(
            ADDON_ROOT
            / "resources"
            / "settings.xml"
        )

        ids = {
            node.get("id")
            for node in tree.iter("setting")
        }

        self.assertNotIn(
            "auto_update", ids
        )

        self.assertIn(
            "update_library", ids
        )

        self.assertIn(
            "update_pvr", ids
        )

    def test_service_shutdown_includes_periodic_workers(self):

        tree = ast.parse(
            (
                ADDON_ROOT / "service.py"
            ).read_text()
        )

        definitions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        cleanup = next(node for node in ast.walk(definitions["run_service"])
                       if isinstance(node, ast.Try) and node.finalbody)
        self.assertIn("_stop_workers(workers)", ast.unparse(ast.Module(body=cleanup.finalbody, type_ignores=[])))
        self.assertIn("workers.extend(workers_periodic)", ast.unparse(definitions["_run_service"]))
        self.assertIn("worker.join", ast.unparse(definitions["_stop_workers"]))


if __name__ == "__main__":
    unittest.main()
