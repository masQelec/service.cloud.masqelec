import ast
import os
import sys
import tempfile
from contextlib import nullcontext
import re
import threading
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from lib import status_messages
from lib import log_records


ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


def load_functions(relative, names, namespace):

    path = ROOT / relative
    tree = ast.parse(path.read_text())

    selected = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in names
    ]

    assert {node.name for node in selected} == set(names)

    module = ast.Module(
        body=selected,
        type_ignores=[],
    )

    exec(
        compile(module, str(path), "exec"),
        namespace,
    )

    return namespace


class CoordinatorTests(unittest.TestCase):

    def setUp(self):

        from lib import pvr_hts_update
        from unittest.mock import patch
        patcher = patch.object(pvr_hts_update, "FACTORY", Path("/nonexistent-cloud-pvr-test"))
        patcher.start()
        self.addCleanup(patcher.stop)

        self.calls = []

        def step(name, result):

            def run(*args, **kwargs):

                self.calls.append(name)

                return result

            return Mock(side_effect=run)

        self.pending = Mock(return_value=False)

        self.runtime = step(
            "tvheadend_update", "UP_TO_DATE"
        )

        self.settings = step(
            "xmltv_settings", "UNCHANGED"
        )

        self.credentials = step(
            "credentials", "UNCHANGED"
        )

        self.playlist = step(
            "playlist", {"status": "UNCHANGED"}
        )

        self.config = step(
            "tvheadend_config",
            {"status": "UNCHANGED"},
        )

        self.health = step("health", "PASS")
        self.iptv_limit = step("iptv_limit", "IPTV_LIMIT_VERIFIED")

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.receipt = (
            Path(temporary.name) / "transition.json"
        )

        self.reconnect_lock = Mock(
            return_value=nullcontext()
        )

        self.ns = load_functions(
            "lib/update_pvr.py",
            {"update_pvr"},
            {
                "constants": SimpleNamespace(
                    CLOUD_BRANCH="21",
                    CLOUD_RAW_BASE="https://example.org",
                ),
                "log_utils": Mock(),
                "log_records": log_records,
                "status_messages": status_messages,
                "re": re,
                "os": os,
                "boot": SimpleNamespace(
                    TRANSACTION_ROOT=(
                        self.receipt.parent / "tvheadend"
                    )
                ),
                "lifecycle": SimpleNamespace(
                    Lifecycle=Mock(
                        return_value=SimpleNamespace(
                            locked=self.reconnect_lock
                        )
                    )
                ),
                "xmltv_activity_allowed": lambda: True,
                "reconcile_xmltv_config": self.config,
                "pending_transaction": self.pending,
                "refetch": SimpleNamespace(pending=Mock(return_value=False)),
                "native_playlist": SimpleNamespace(
                    busy=Mock(return_value=False),
                    RECEIPT=self.receipt
                ),
                "sync_compatible_playlist": self.playlist,
                "enforce_iptv_limit": self.iptv_limit,
                "pvr_iptv_limit": SimpleNamespace(
                    READY={"IPTV_LIMIT_VERIFIED"}, ensure_prestart=Mock(), LimitError=type("LimitError", (RuntimeError,), {}),
                ),
                "update_installed_tvheadend": self.runtime,
                "convergence": SimpleNamespace(check=Mock(return_value="CONVERGED"), CONVERGED="CONVERGED"),
                "_tvh_api_get_json": Mock(),
                "runtime": SimpleNamespace(
                    run=self.runtime
                ),
                "pvr_epg_settings": SimpleNamespace(
                    ensure_settings=self.settings, EpgSettingsError=ValueError
                ),
                "pvr_credentials": SimpleNamespace(
                    ensure_credentials=self.credentials
                ),
                "pvr_playlist": SimpleNamespace(
                    update=self.playlist, PlaylistError=ValueError
                ),
                "pvr_config": SimpleNamespace(
                    ensure_config=self.config, ConfigError=ValueError
                ),
                "check_stack": self.health,
                "UPDATE_SUCCESS": {
                    "UPDATED",
                    "UP_TO_DATE",
                    "NO_RELEASE",
                    "LOCAL_NEWER",
                    "ROLLED_BACK",
                    "FAILED_PACKAGE_BLOCKED",
                },
                "RECOVERY_TERMINAL": {
                    "NO_PENDING",
                    "COMMITTED",
                    "ROLLED_BACK",
                    "CANCELLED",
                },
            },
        )

    def run_cycle(self, **kwargs):
        return self.ns["update_pvr"](**kwargs)

    def test_claimed_reconnect_restored_before_limit_only(self):
        import lib

        from lib import pvr_reconnect_runtime as reconnect
        from lib import pvr_native_playlist as native

        path = reconnect.receipt_path(self.receipt)

        native.write_receipt(path, {
            "schema": 1,
            "transition": "a" * 64,
            "phase": "claimed",
        })

        enabled = False
        writes = []

        def rpc(method, params=None, **kwargs):
            nonlocal enabled

            if method == "Addons.GetAddonDetails":
                return True, {
                    "addon": {"enabled": enabled}
                }, None

            if method == "Addons.SetAddonEnabled":
                self.assertEqual(params["addonid"], "pvr.hts")
                self.assertIs(params["enabled"], True)

                enabled = True
                writes.append(enabled)

                return True, "OK", None

            raise AssertionError(method)

        api = SimpleNamespace(jsonrpc_try=rpc)

        with patch.dict(sys.modules, {
            "lib.jsonrpc_utils": api
        }), patch.object(
            lib, "jsonrpc_utils", api, create=True
        ):
            result = self.run_cycle(limit_only=True)

            self.assertEqual(result["status"], "DEFERRED")
            self.assertEqual(
                result["deferred"], ["pvr_reconnect"]
            )
            self.assertEqual(self.calls, [])
            self.assertTrue(enabled)
            self.assertEqual(writes, [True])
            self.reconnect_lock.assert_called_once()

            self.assertEqual(
                native.read_private(path)["phase"],
                "completed"
            )

            # No second reconnect on the following cycle.
            result = self.run_cycle(limit_only=True)

            self.assertEqual(result["status"], "OK")
            self.assertEqual(self.calls, ["iptv_limit"])
            self.assertEqual(writes, [True])
            self.assertFalse(path.exists())

    def test_invalid_reconnect_receipt_blocks_maintenance(self):
        import lib

        from lib import pvr_reconnect_runtime as reconnect
        from lib import pvr_native_playlist as native

        path = reconnect.receipt_path(self.receipt)

        native.write_receipt(path, {
            "schema": 1,
            "transition": "a" * 64,
            "phase": "invalid",
        })

        api = SimpleNamespace(jsonrpc_try=Mock())

        with patch.dict(sys.modules, {
            "lib.jsonrpc_utils": api
        }), patch.object(
            lib, "jsonrpc_utils", api, create=True
        ):
            result = self.run_cycle()

        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(
            result["steps"]["pvr_reconnect"],
            "BLOCKED_RECEIPT_CONFLICT"
        )
        self.assertEqual(self.calls, [])
        self.assertTrue(path.exists())
        api.jsonrpc_try.assert_not_called()

    def test_limit_only_runs_without_optional_maintenance(self):
        result = self.run_cycle(limit_only=True)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(self.calls, ["iptv_limit"])
        self.playlist.assert_not_called()

    def test_no_release_keeps_native_maintenance(self):

        self.runtime.side_effect = None
        self.runtime.return_value = "NO_RELEASE"

        result = self.run_cycle()

        self.assertEqual(result["status"], "OK")

        self.playlist.assert_called_once()
        self.config.assert_called_once()
        self.health.assert_called_once()

    def test_normal_cycle(self):

        self.assertEqual(
            self.run_cycle()["status"], "OK"
        )

        self.assertEqual(
            self.calls,
            [
                "iptv_limit",
                "credentials",
                "xmltv_settings",
                "tvheadend_update",
                "playlist",
                "tvheadend_config",
                "health",
            ],
        )

    def test_pending_refetch_blocks_binary_update(self):
        self.ns["refetch"].pending.return_value = True
        self.run_cycle()
        self.runtime.assert_not_called()
        self.playlist.assert_called_once()

    def test_unverified_iptv_limit_blocks_playlist(self):
        self.iptv_limit.side_effect = None
        self.iptv_limit.return_value = "DEFERRED_IPTV_LIMIT_API"
        result = self.run_cycle()
        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(result["deferred"], ["iptv_limit"])
        self.playlist.assert_not_called()
        self.runtime.assert_not_called()

    def test_recovery_has_priority(self):

        self.pending.side_effect = [True, False, False]

        self.runtime.side_effect = None
        self.runtime.return_value = "ROLLED_BACK"

        result = self.run_cycle()

        self.assertEqual(
            result["status"], "DEFERRED"
        )

        self.assertTrue(
            self.runtime.call_args.kwargs["recover_only"]
        )

        self.settings.assert_called_once()
        self.playlist.assert_called_once()
        self.config.assert_called_once()
        self.runtime.assert_called_once()

    def test_recovery_failure_blocks_other_operations(self):

        self.pending.return_value = True

        self.runtime.side_effect = RuntimeError(
            "recovery failed"
        )

        self.assertEqual(
            self.run_cycle()["status"], "FAILED"
        )

        self.settings.assert_not_called()
        self.credentials.assert_not_called()
        self.playlist.assert_not_called()
        self.config.assert_not_called()

    def test_xmltv_failure_blocks_binary_update(self):

        self.settings.side_effect = RuntimeError(
            "settings failed"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")

        self.runtime.assert_not_called()
        self.playlist.assert_called_once()

    def test_playback_only_defers_binary_update(self):

        self.runtime.side_effect = None
        self.runtime.return_value = "DEFERRED_ACTIVITY"

        result = self.run_cycle()

        self.assertEqual(
            result["status"], "DEFERRED"
        )

        self.playlist.assert_called_once()
        self.config.assert_called_once()
        self.health.assert_called_once()

    def test_pending_after_update_blocks_mutations(self):

        self.pending.side_effect = [False, True]

        self.runtime.side_effect = RuntimeError(
            "update interrupted"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")

        self.credentials.assert_called_once()
        self.playlist.assert_not_called()
        self.settings.assert_called_once()
        self.runtime.assert_called_once()

        self.assertEqual(
            self.calls,
            ["iptv_limit", "credentials", "xmltv_settings"],
        )

        self.assertIn(
            "pending_transaction", result["failures"]
        )

        self.config.assert_not_called()
        self.health.assert_not_called()

    def test_credentials_failure_blocks_playlist_and_update(self):

        self.credentials.side_effect = RuntimeError(
            "credentials unavailable"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")

        self.playlist.assert_not_called()
        self.runtime.assert_not_called()
        self.config.assert_called_once()
        self.health.assert_called_once()

    def test_health_failure_not_success(self):

        self.health.side_effect = RuntimeError(
            "PVR unavailable"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")

        self.assertIn("health", result["failures"])


    def test_playlist_download_failure_blocks_convergence(self):

        self.playlist.side_effect = RuntimeError(
            "download failed"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")
        self.assertIn("playlist", result["failures"])

        self.runtime.assert_called_once()
        self.config.assert_not_called()
        self.health.assert_not_called()


    def test_playlist_invalid_status_blocks_convergence(self):

        self.playlist.side_effect = None
        self.playlist.return_value = {
            "status": "INVALID_PLAYLIST"
        }

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")
        self.assertIn("playlist", result["failures"])

        self.runtime.assert_called_once()


    def test_credentials_invalid_status_blocks_update(self):

        self.credentials.side_effect = None
        self.credentials.return_value = "INVALID"

        result = self.run_cycle()

        self.assertEqual(result["status"], "FAILED")
        self.assertIn("credentials", result["failures"])

        self.playlist.assert_not_called()
        self.runtime.assert_not_called()


    def test_updated_playlist_follows_binary_update(self):

        def update_playlist(*args, **kwargs):

            self.calls.append("playlist")

            return {"status": "UPDATED"}

        def update_tvheadend(*args, **kwargs):

            self.calls.append("tvheadend_update")

            self.assertEqual(
                self.calls,
                [
                    "iptv_limit",
                    "credentials",
                    "xmltv_settings",
                    "tvheadend_update",
                ],
            )

            return "UPDATED"

        self.playlist.side_effect = update_playlist
        self.runtime.side_effect = update_tvheadend

        result = self.run_cycle()

        self.assertEqual(result["status"], "OK")

        self.assertEqual(
            result["steps"]["playlist"], "UPDATED"
        )

        self.assertEqual(
            result["steps"]["tvheadend_update"],
            "UPDATED",
        )


    def test_pending_convergence_defers_binary_update(self):

        self.runtime.side_effect = None

        self.runtime.return_value = (
            "DEFERRED_PLAYLIST_CONVERGENCE"
        )

        result = self.run_cycle()

        self.assertEqual(result["status"], "DEFERRED")

        self.assertEqual(
            result["deferred"], ["tvheadend_update"]
        )

        self.assertEqual(result["failures"], [])

        self.playlist.assert_called_once()
        self.config.assert_called_once()
        self.health.assert_called_once()


    def test_first_install_provisioned_credentials(self):

        def provision(*args, **kwargs):

            self.calls.append("credentials")

            return "PROVISIONED"

        self.credentials.side_effect = provision

        result = self.run_cycle()

        self.assertEqual(result["status"], "OK")

        self.assertEqual(
            result["steps"]["credentials"],
            "PROVISIONED",
        )

        self.assertEqual(
            self.calls,
            [
                "iptv_limit",
                "credentials",
                "xmltv_settings",
                "tvheadend_update",
                "playlist",
                "tvheadend_config",
                "health",
            ],
        )

        self.playlist.assert_called_once()
        self.runtime.assert_called_once()


class WorkerTests(unittest.TestCase):

    def setUp(self):

        self.clock = 100.0

        self.update = Mock(
            return_value={"status": "OK"}
        )

        self.success = Mock()
        self.failure = Mock()
        self.cooldown = Mock(return_value=False)

        self.settings = Mock(return_value=True)

        self.prefs = {
            "update_enabled": True,
            "update_period_hours": 12,
        }

        from lib.persistent_scheduler import Schedule

        self.schedule = Schedule(None, "boot", "kodi", "1", clock=lambda: self.clock)

        self.ns = load_functions(
            "service.py",
            {
                "_run_pvr_cycle",
                "_update_pvr_wrapper",
                "_periodic_pvr_worker",
                "_scheduled_pvr",
                "_plan",
            },
            {
                "time": SimpleNamespace(
                    monotonic=lambda: self.clock
                ),
                "_PVR_LOCK": threading.Lock(),
                "_schedule": self.schedule,
                "_last_iptv_limit_attempt_ts": None,
                "_pvr_startup_finished_ts": None,
                "_PVR_RETRY_SECS": 300,
                "_task_is_in_cooldown": self.cooldown,
                "_task_mark_success": self.success,
                "_task_mark_failure": self.failure,
                "_get_bool_setting": self.settings,
                "_load_pvr_prefs": lambda: self.prefs,
                "_hours_to_secs": lambda h: h * 3600,
                "update_pvr": self.update,
                "log": Mock(),
            },
        )

    def startup(self):
        self.ns["_update_pvr_wrapper"]()

    def periodic(self):
        self.ns["_periodic_pvr_worker"]()

    def test_periodic_waits_for_startup(self):

        self.periodic()

        self.update.assert_not_called()

    def test_startup_and_periodic(self):

        self.startup()

        self.update.assert_called_once()

        self.periodic()

        self.update.assert_called_once()

        self.clock += 12 * 3600

        self.periodic()

        self.assertEqual(
            self.update.call_count, 2
        )

    def test_deferred_retry(self):

        self.update.return_value = {
            "status": "DEFERRED",
            "deferred": ["tvheadend_update"],
        }

        self.startup()

        self.success.assert_not_called()
        self.failure.assert_not_called()

        self.clock += 299

        self.periodic()

        self.update.assert_called_once()

        self.clock += 1

        self.periodic()

        self.assertEqual(
            self.update.call_count, 2
        )

    def test_failure_retry(self):

        self.update.return_value = {
            "status": "FAILED",
            "failures": ["playlist"],
        }

        self.startup()

        self.failure.assert_called_once()
        self.success.assert_not_called()

        self.clock += 300

        self.periodic()

        self.assertEqual(
            self.update.call_count, 2
        )

    def test_cooldown_respected(self):

        self.cooldown.return_value = True

        self.startup()

        self.clock += 12 * 3600

        self.periodic()

        self.assertEqual(self.update.call_args_list, [call(limit_only=True), call(limit_only=True)])

    def test_shared_lock(self):

        lock = self.ns["_PVR_LOCK"]

        lock.acquire()

        try:

            self.ns["_run_pvr_cycle"]()

            self.update.assert_not_called()

        finally:

            lock.release()

    def test_startup_disabled_periodic_respected(self):

        self.settings.return_value = False

        self.startup()

        self.periodic()

        self.update.assert_called_once_with(limit_only=True)

        self.clock += 12 * 3600

        self.periodic()

        self.assertEqual(self.update.call_args_list, [call(limit_only=True), call()])

    def test_periodic_disabled(self):

        self.startup()

        self.prefs["update_enabled"] = False

        self.clock += 24 * 3600

        self.periodic()

        self.assertEqual(self.update.call_args_list, [call(), call(limit_only=True)])

    def test_zero_period(self):

        self.startup()

        self.prefs["update_period_hours"] = 0

        self.clock += 24 * 3600

        self.periodic()

        self.assertEqual(self.update.call_args_list, [call(), call(limit_only=True)])

    def test_retry_measured_after_completion(self):

        def slow_update():

            self.clock += 900

            return {
                "status": "DEFERRED",
            }

        self.update.side_effect = slow_update

        self.startup()

        self.periodic()

        self.update.assert_called_once()


if __name__ == "__main__":
    unittest.main()
