import ast
import threading
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


root = Path(__file__).resolve().parents[2]

source = (
    root / "service.cloud.masqelec/service.py"
).read_text()

tree = ast.parse(source)

selected = {
    "_catalog_apply_idle",
    "_catalog_online_idle",
    "_client_catalog_ready",
    "_sync_client_catalog",
    "_catalog_bootstrap_worker",
    "_plan",
    "_library_accessible",
    "_scheduled_library",
    "_scheduled_clean", "_scheduled_client_sync", "_save_checkpoint",
    "_startup_maintenance_wrapper",
}

functions = [
    node for node in tree.body
    if isinstance(node, ast.FunctionDef)
    and node.name in selected
]

assert {node.name for node in functions} == selected

code = compile(
    ast.Module(body=functions, type_ignores=[]),
    "isolated_catalog_service",
    "exec"
)


class ServiceIntegrationTests(unittest.TestCase):

    def setUp(self):

        self.role = "CLIENT"
        self.online = True
        self.mounted = False
        self.needed = True
        self.pending = False
        self.playing = False
        self.rpc_idle = True
        self.aborted = False

        self.monitor = SimpleNamespace(
            abortRequested=lambda: self.aborted
        )

        self.lock = threading.Lock()

        def sync(*, report_success, **kwargs):
            if report_success:
                report_success(True)
            return True

        self.catalog = SimpleNamespace(
            bootstrap_needed=lambda: self.needed,
            bootstrap_pending=lambda: self.pending,
            sync_catalog_https=Mock(side_effect=sync),
            verify_catalog_db_vs_fs=Mock(return_value={"total": {"extra": 0, "missing": 1}}),
            generate_catalog=Mock()
        )

        self.utils = SimpleNamespace(
            is_client=lambda: self.role == "CLIENT",
            is_online=lambda: self.online,
            load_catalog_github=Mock(return_value=True)
        )

        self.logger = SimpleNamespace(
            state=Mock(),
            clear_state=Mock(),
            exception=Mock()
        )

        from lib import persistent_scheduler

        self.ns = {
            "xbmc": SimpleNamespace(
                Monitor=lambda: self.monitor,
                Player=lambda: SimpleNamespace(
                    isPlaying=lambda: self.playing
                ),
                getCondVisibility=lambda _: self.playing,
                executeJSONRPC=Mock()
            ),
            "rclone_two_mount_kodi_idle": SimpleNamespace(
                is_playback_idle=lambda _: self.rpc_idle
            ),
            "device_utils": SimpleNamespace(
                get_device_role=lambda: self.role
            ),
            "core_catalog": self.catalog,
            "utils": self.utils,
            "_LIBRARY_LOCK": self.lock,
            "_mounts_ready": lambda: self.mounted,
            "log_utils": self.logger,
            "log": Mock(),
            "_schedule": None,
            "_clean_pending": False,
            "_library_available": lambda: True,
            "_task_is_in_cooldown": lambda _: False,
            "_hours_to_secs": lambda hours: hours * 3600,
            "persistent_scheduler": persistent_scheduler,
            "update_library_silent": Mock(return_value=True),
            "_run_library_clean": Mock(return_value=True),
            "_load_library_prefs": lambda: {
                "clean_enabled": True,
                "update_enabled": True,
                "update_on_start": True,
                "clean_period_hours": 12,
                "update_period_hours": 6,
            },
            "time": __import__("time")
        }

        exec(code, self.ns)

    def bootstrap(self, **kwargs):

        return self.ns["_catalog_bootstrap_worker"](
            self.monitor, **kwargs
        )

    def assert_no_sync(self):

        self.catalog.sync_catalog_https.assert_not_called()

    def test_empty_client_without_mounts(self):

        self.bootstrap()

        kwargs = (
            self.catalog.sync_catalog_https.call_args.kwargs
        )

        self.assertTrue(kwargs["bootstrap"])
        self.assertTrue(kwargs["can_apply"]())

        self.assertFalse(self.mounted)
        self.assertFalse(self.lock.locked())

    def test_master_is_excluded(self):

        self.role = "MASTER"

        self.bootstrap()

        self.assert_no_sync()

    def test_unknown_role_is_excluded(self):

        self.role = "UNKNOWN"

        self.bootstrap()

        self.assert_no_sync()

    def test_complete_catalog_skips_download(self):

        self.needed = False

        self.bootstrap()

        self.assert_no_sync()

    def test_offline_skips_download(self):

        self.online = False

        self.bootstrap()

        self.assert_no_sync()

    def test_playback_blocks_bootstrap(self):

        self.playing = True

        self.bootstrap()

        self.assert_no_sync()

    def test_rpc_uncertainty_blocks_bootstrap(self):

        self.rpc_idle = False

        self.bootstrap()

        self.assert_no_sync()

    def test_abort_blocks_bootstrap(self):

        self.aborted = True

        self.bootstrap()

        self.assert_no_sync()

    def test_library_lock_blocks_bootstrap(self):

        with self.lock:
            self.bootstrap()

        self.assert_no_sync()

    def test_pending_without_mounts_is_additive(self):

        self.pending = True

        self.bootstrap(reconcile=True)

        kwargs = (
            self.catalog.sync_catalog_https.call_args.kwargs
        )

        self.assertTrue(kwargs["bootstrap"])
        self.assertTrue(kwargs["can_apply"]())

    def test_pending_with_mounts_can_reconcile(self):

        self.pending = True
        self.mounted = True

        self.bootstrap(reconcile=True)

        kwargs = (
            self.catalog.sync_catalog_https.call_args.kwargs
        )

        self.assertFalse(kwargs["bootstrap"])
        self.assertTrue(kwargs["can_apply"]())

        # The same guard must close if mounts disappear.
        self.mounted = False

        self.assertFalse(kwargs["can_apply"]())

    def test_startup_never_reconciles_pending_offline(self):

        self.pending = True

        self.bootstrap()

        kwargs = (
            self.catalog.sync_catalog_https.call_args.kwargs
        )

        self.assertTrue(kwargs["bootstrap"])

    def test_catalog_guard_rechecked_after_download(self):

        self.bootstrap()

        guard = (
            self.catalog.sync_catalog_https
            .call_args.kwargs["can_apply"]
        )

        self.assertTrue(guard())

        self.playing = True

        self.assertFalse(guard())

    def test_ordinary_sync_requires_mounts(self):

        self.assertFalse(
            self.ns["_sync_client_catalog"]()
        )

        self.assert_no_sync()

    def test_ordinary_sync_first_recovers_missing_category(self):

        self.mounted = True

        self.ns["_sync_client_catalog"]()

        kwargs = (
            self.catalog.sync_catalog_https.call_args.kwargs
        )

        self.assertTrue(kwargs["bootstrap"])

    def test_pending_catalog_blocks_library(self):

        self.assertFalse(
            self.ns["_client_catalog_ready"]()
        )

        self.needed = False

        self.assertTrue(
            self.ns["_client_catalog_ready"]()
        )

    def test_catalog_exception_blocks_library(self):

        self.catalog.bootstrap_needed = Mock(
            side_effect=ValueError("test")
        )

        self.assertFalse(
            self.ns["_client_catalog_ready"]()
        )

    def test_worker_releases_lock_after_exception(self):

        self.catalog.sync_catalog_https.side_effect = (
            RuntimeError("synthetic")
        )

        self.bootstrap()

        self.assertFalse(self.lock.locked())

        self.logger.exception.assert_called_once()

    def test_master_startup_performs_one_confirmed_scan(self):
        self.role = "MASTER"
        self.mounted = True
        self.ns["_startup_maintenance_wrapper"](self.monitor)
        self.ns["update_library_silent"].assert_called_once()

    def test_pending_catalog_blocks_startup_clean_and_scan(self):

        self.mounted = True
        self.pending = True

        self.ns["_startup_maintenance_wrapper"](
            self.monitor
        )

        self.ns["_run_library_clean"].assert_not_called()
        self.ns["update_library_silent"].assert_not_called()

        self.assertFalse(self.lock.locked())

    def test_complete_catalog_allows_startup_maintenance(self):

        self.mounted = True
        self.needed = False

        self.ns["_startup_maintenance_wrapper"](
            self.monitor
        )

        self.ns["_run_library_clean"].assert_called_once()
        self.ns["update_library_silent"].assert_called_once()

        self.assertFalse(self.lock.locked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
