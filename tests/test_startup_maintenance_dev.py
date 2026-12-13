# -*- coding: utf-8 -*-
"""Regresión del mantenimiento DEVELOP sin cargar dependencias Kodi."""
import ast
import unittest
from types import SimpleNamespace
from threading import Lock
from unittest.mock import Mock
from pathlib import Path


_SERVICE = Path(__file__).resolve().parents[1] / "service.cloud.masqelec" / "service.py"


def _function(name):
    module = ast.parse(_SERVICE.read_text(encoding="utf-8"))
    return next(node for node in module.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == name)


def _calls(node):
    return [
        n.func.attr if isinstance(n.func, ast.Attribute) else n.func.id
        for n in ast.walk(node)
        if isinstance(n, ast.Call)
        and isinstance(n.func, (ast.Attribute, ast.Name))
    ]


class StartupMaintenanceDevelopTests(unittest.TestCase):
    def test_startup_restores_scan_and_keeps_catalog(self):
        fn = _function("_startup_maintenance_wrapper")
        names = _calls(fn)
        self.assertIn("update_library_silent", names)
        self.assertIn("generate_catalog", names)
        self.assertIn("load_catalog_github", names)

    def test_startup_scan_respects_preferences_and_lock(self):
        import ast

        fn = _function("_startup_maintenance_wrapper")

        guarded = [
            node for node in ast.walk(fn)
            if isinstance(node, ast.If)
            and "update_library_silent" in _calls(node)
            and "prefs" in ast.unparse(node.test)
            and "update_enabled" in ast.unparse(node.test)
            and "update_on_start" in ast.unparse(node.test)
        ]
        self.assertTrue(
            guarded,
            "El Scan inicial debe respetar ambas preferencias"
        )

        names = _calls(fn)
        self.assertIn("acquire", names)
        self.assertIn("release", names)

    def test_periodic_scan_still_active(self):
        fn = _function("_periodic_update_worker")
        self.assertIn("update_library_silent", _calls(fn))

    def test_startup_defers_periodic_scan(self):
        fn = _function("_startup_maintenance_wrapper")
        assignments = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_last_update_ts"
                    for t in n.targets)
        ]
        self.assertTrue(assignments, "No se difiere el primer Scan periódico")


class StartupShutdownTests(unittest.TestCase):
    def run_maintenance(self, phase=None, client=False):
        monitor = Mock()
        monitor.abortRequested.return_value = False

        def abort(*args, **kwargs):
            monitor.abortRequested.return_value = True
            return False

        catalog = Mock()
        catalog.bootstrap_needed.return_value = False
        catalog.bootstrap_pending.return_value = False
        publish = Mock()
        clean = Mock(return_value=True)
        scan = Mock(return_value=True)
        verify = Mock()
        lock = Lock()
        phases = {"sync": catalog.sync_catalog_https, "clean": clean,
                  "scan": scan, "generate": catalog.generate_catalog}
        catalog.sync_catalog_https.return_value = False
        verify.return_value = {"total": {"extra": 1}}
        if phase:
            phases[phase].side_effect = abort

        namespace = {
            "utils": SimpleNamespace(is_online=lambda: True, is_client=lambda: client,
                                     load_catalog_github=publish),
            "core_catalog": catalog,
            "xbmc": SimpleNamespace(Monitor=lambda: monitor,
                Player=lambda: SimpleNamespace(isPlaying=lambda: False),
                getCondVisibility=lambda _: False, executeJSONRPC=Mock()),
            "rclone_two_mount_kodi_idle": SimpleNamespace(is_playback_idle=lambda _: True),
            "_mounts_ready": lambda: True,
            "_load_library_prefs": lambda: {
                "clean_enabled": True, "update_enabled": True, "update_on_start": True,
            },
            "_client_verify_db_vs_fs": verify,
            "_LIBRARY_LOCK": lock,
            "_run_library_clean": clean,
            "update_library_silent": scan,
            "log": Mock(),
            "log_utils": Mock(),
            "time": Mock(),
        }
        code = compile(ast.Module(body=[_function(name) for name in (
            "_startup_maintenance_wrapper", "_catalog_apply_idle", "_catalog_online_idle",
            "_client_catalog_ready", "_sync_client_catalog")],
                                  type_ignores=[]), str(_SERVICE), "exec")
        exec(code, namespace)
        namespace["_startup_maintenance_wrapper"](monitor)
        self.assertFalse(lock.locked())
        return catalog, publish, clean, scan, verify

    def test_abort_during_master_scan_does_not_start_catalog(self):
        catalog, publish, _, scan, _ = self.run_maintenance("scan")
        scan.assert_called_once()
        catalog.generate_catalog.assert_not_called()
        publish.assert_not_called()

    def test_abort_during_master_clean_does_not_start_scan(self):
        catalog, publish, clean, scan, _ = self.run_maintenance("clean")
        clean.assert_called_once()
        scan.assert_not_called()
        catalog.generate_catalog.assert_not_called()
        publish.assert_not_called()

    def test_abort_during_master_generation_does_not_publish(self):
        catalog, publish, _, _, _ = self.run_maintenance("generate")
        catalog.generate_catalog.assert_called_once()
        publish.assert_not_called()

    def test_abort_during_client_sync_does_not_start_verification(self):
        catalog, _, clean, scan, verify = self.run_maintenance("sync", client=True)
        catalog.sync_catalog_https.assert_called_once()
        verify.assert_not_called()
        clean.assert_not_called()
        scan.assert_not_called()

    def test_normal_master_generates_and_publishes(self):
        catalog, publish, clean, scan, _ = self.run_maintenance()
        clean.assert_called_once()
        scan.assert_called_once()
        catalog.generate_catalog.assert_called_once()
        publish.assert_called_once()

    def test_normal_client_syncs_and_scans(self):
        catalog, publish, clean, scan, verify = self.run_maintenance(client=True)
        catalog.sync_catalog_https.assert_called_once()
        clean.assert_called_once()
        scan.assert_called_once()
        catalog.generate_catalog.assert_not_called()
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
