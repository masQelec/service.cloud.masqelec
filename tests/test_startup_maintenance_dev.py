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


class StartupShutdownTests(unittest.TestCase):
    def run_maintenance(self, phase=None, client=False, mounts=True, online=True, **settings):
        monitor = Mock()
        monitor.abortRequested.return_value = False

        def abort(*args, **kwargs):
            monitor.abortRequested.return_value = True
            return False

        catalog = Mock()
        catalog.bootstrap_needed.return_value = False
        catalog.bootstrap_pending.return_value = False
        publish = Mock(return_value=True)
        clean = Mock(return_value=True)
        scan = Mock(return_value=True)
        verify = Mock()
        lock = Lock()
        phases = {"sync": catalog.sync_catalog_https, "clean": clean,
                  "scan": scan, "generate": catalog.generate_catalog}
        def sync(*, report_success, **kwargs):
            report_success(False)
            return False

        catalog.sync_catalog_https.side_effect = sync
        verify.return_value = {"total": {"extra": 1, "missing": 0}}
        catalog.verify_catalog_db_vs_fs = verify
        if phase:
            phases[phase].side_effect = abort

        from lib import persistent_scheduler

        namespace = {
            "utils": SimpleNamespace(is_online=lambda: online, is_client=lambda: client,
                                     load_catalog_github=publish),
            "core_catalog": catalog,
            "quiesce": SimpleNamespace(ROOT=None, has_kodi_jobs=lambda _: False),
            "xbmc": SimpleNamespace(Monitor=lambda: monitor,
                Player=lambda: SimpleNamespace(isPlaying=lambda: False),
                getCondVisibility=lambda _: False, executeJSONRPC=Mock()),
            "rclone_two_mount_kodi_idle": SimpleNamespace(is_playback_idle=lambda _: True),
            "_mounts_ready": lambda: mounts,
            "_load_library_prefs": lambda: {
                **dict(clean_enabled=True, update_enabled=True, update_on_start=True,
                       clean_period_hours=12, update_period_hours=6), **settings,
            },
            "_schedule": None,
            "_clean_pending": False,
            "_library_available": lambda: True,
            "_task_is_in_cooldown": lambda _: False,
            "_hours_to_secs": lambda h: h * 3600,
            "persistent_scheduler": persistent_scheduler,
            "_LIBRARY_LOCK": lock,
            "_run_library_clean": clean,
            "update_library_silent": scan,
            "log": Mock(),
            "log_utils": Mock(),
            "time": Mock(),
        }
        code = compile(ast.Module(body=[_function(name) for name in (
            "_startup_maintenance_wrapper", "_catalog_apply_idle", "_catalog_online_idle",
            "_plan", "_library_accessible", "_scheduled_clean", "_scheduled_client_sync", "_save_checkpoint", "_scheduled_library",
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

    def test_client_sync_and_local_library_without_onedrive(self):
        catalog, publish, clean, scan, verify = self.run_maintenance(client=True, mounts=False)
        catalog.sync_catalog_https.assert_called_once()
        clean.assert_called_once()
        scan.assert_called_once()
        publish.assert_not_called()

    def test_master_remote_work_requires_multimedia_mounts(self):
        catalog, publish, clean, scan, _ = self.run_maintenance(mounts=False)
        clean.assert_not_called()
        scan.assert_not_called()
        publish.assert_not_called()

    def test_client_cleanup_scoped_to_local_sources(self):
        monitor = Mock()
        monitor.abortRequested.return_value = False
        catalog = SimpleNamespace(
            MOVIES_DIR="/storage/videos", TV_DIR="/storage/tvshows",
            verify_catalog_db_vs_fs=Mock(side_effect=[
                {"total": {"extra": 1}, "extra_samples": ["videos/a.strm"]},
                {"total": {"extra": 0}}]))
        scoped = Mock(return_value="completed")
        probe = Mock(side_effect=AssertionError("Remote access is not a dependency"))
        namespace = {"_client_catalog_ready": lambda: True,
                     "_library_available": lambda: True,
                     "_task_is_in_cooldown": lambda _: False,
                     "_clean_pending": False, "_clean_storage_failures": 0,
                     "core_catalog": catalog, "clean_library_silent": scoped,
                     "_check_clean_storage": probe, "_task_mark_success": Mock(),
                     "log_utils": Mock()}
        exec(compile(ast.Module(body=[_function("_run_library_clean")], type_ignores=[]),
                     str(_SERVICE), "exec"), namespace)
        self.assertTrue(namespace["_run_library_clean"](monitor, True))
        scoped.assert_called_once_with(directory="/storage/videos")
        probe.assert_not_called()

    def test_client_scan_scoped_to_local_sources(self):
        dispatch = Mock(return_value=True)
        namespace = {"utils": SimpleNamespace(is_client=lambda: True),
                     "_client_catalog_ready": lambda: True,
                     "core_catalog": SimpleNamespace(MOVIES_DIR="/storage/videos",
                                                     TV_DIR="/storage/tvshows")}
        exec(compile(ast.Module(body=[_function("update_library_silent")], type_ignores=[]),
                     str(_SERVICE), "exec"), namespace)
        outer = namespace["update_library_silent"]
        namespace["update_library_silent"] = dispatch
        self.assertTrue(outer())
        self.assertEqual([call.kwargs["directory"] for call in dispatch.call_args_list],
                         ["/storage/videos", "/storage/tvshows"])

    def test_startup_preferences_disable_scan_without_disabling_catalog(self):
        for setting in ("update_enabled", "update_on_start"):
            with self.subTest(setting=setting):
                catalog, publish, clean, scan, _ = self.run_maintenance(**{setting: False})
                scan.assert_not_called()
                catalog.generate_catalog.assert_called_once()
                publish.assert_called_once()


if __name__ == "__main__":
    unittest.main()
