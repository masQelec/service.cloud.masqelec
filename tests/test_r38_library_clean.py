import ast
import json
import errno
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from lib import fuse_probe

SOURCE = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/service.py"


def load(*names, **env):
    env.setdefault('_library_priority_status', lambda cancel=False: None)
    tree = ast.parse(SOURCE.read_text())
    selected = [node for node in tree.body if getattr(node, "name", None) in names]
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"), env)
    return env


class Monitor:
    def abortRequested(self):
        return False


class LibraryCleanTests(unittest.TestCase):
    def test_result_order_and_legacy_completion(self):
        env = load("_LibraryCleanMonitor", xbmc=SimpleNamespace(Monitor=Monitor), json=json)
        mon = env["_LibraryCleanMonitor"]()
        mon.onNotification("xbmc", "VideoLibrary.OnCleanResult", '{"status":"completed"}')
        self.assertIsNone(mon.result)
        mon.onNotification("xbmc", "VideoLibrary.OnCleanStarted", "{}")
        mon.onNotification("xbmc", "VideoLibrary.OnCleanFinished", "null")
        self.assertEqual(mon.result, "unknown")
        mon = env["_LibraryCleanMonitor"]()
        mon.onNotification("xbmc", "VideoLibrary.OnCleanStarted", "{}")
        mon.onNotification("xbmc", "VideoLibrary.OnCleanResult", '{"status":"completed"}')
        mon.onNotification("xbmc", "VideoLibrary.OnCleanFinished", "{}")
        self.assertEqual(mon.result, "completed")

    def test_rpc_ack_without_result_never_means_complete(self):
        accepted = Mock(return_value="OK")
        monitor = Mock(started=False, result=None)
        monitor.abortRequested.return_value = False
        pending = Mock()
        env = load("clean_library_silent", _LibraryCleanMonitor=lambda: monitor,
                   quiesce=SimpleNamespace(
                       ROOT=Path("/fixture"),
                       closed=Mock(return_value=False),
                       kodi_job=Mock(return_value=pending)),
                   _library_available=lambda: True, log_utils=Mock(), log=Mock(),
                   jsonrpc_utils=SimpleNamespace(jsonrpc_call=accepted),
                   time=SimpleNamespace(monotonic=Mock(side_effect=(0, 7))))
        self.assertEqual(env["clean_library_silent"](), "unknown")
        accepted.assert_called_once_with("VideoLibrary.Clean", {"showdialogs": False})
        pending.unlink.assert_not_called()

    def test_automatic_cleanup_does_not_submit_during_playback(self):
        rpc = Mock()
        mon = Monitor()
        env = load("clean_library_silent", _LibraryCleanMonitor=lambda: mon,
                   _library_available=lambda: False, log_utils=Mock(),
                   quiesce=SimpleNamespace(
                       ROOT=Path("/fixture"),
                       closed=Mock(return_value=False)),
                   jsonrpc_utils=SimpleNamespace(jsonrpc_call=rpc))
        self.assertEqual(env["clean_library_silent"](), "deferred")
        rpc.assert_not_called()

    def test_gaming_admission_blocks_new_cleanup(self):
        rpc = Mock()
        job = Mock()

        env = load(
            "clean_library_silent",
            _LibraryCleanMonitor=Monitor,
            _library_available=lambda: True,
            log_utils=Mock(),
            quiesce=SimpleNamespace(
                ROOT=Path("/fixture"),
                closed=Mock(return_value=True),
                kodi_job=job),
            jsonrpc_utils=SimpleNamespace(jsonrpc_call=rpc))

        self.assertEqual(env["clean_library_silent"](), "deferred")
        rpc.assert_not_called()
        job.assert_not_called()

    def scenario(self, result, probe=False, extra=0, client=True, ready=True,
                 mounted=True, extra_after=0, inventory_error=False):
        clean = Mock(return_value=result)
        mark = Mock()
        env = load("_run_library_clean", _library_available=lambda: True,
                   _client_catalog_ready=lambda: ready, _mounts_ready=lambda: mounted,
                   _task_is_in_cooldown=lambda _: False, _sample_master_library=lambda: ["fixture"],
                   _check_clean_storage=lambda *x: probe, _clean_pending=False,
                   errno=errno, _clean_probe_context=(2, 'lectura del montaje', errno.EIO),
                   _clean_storage_failures=0,
                   core_catalog=SimpleNamespace(
                       MOVIES_DIR="/storage/videos", TV_DIR="/storage/tvshows",
                       verify_catalog_db_vs_fs=Mock(side_effect=(
                           OSError("Unverified local inventory") if inventory_error else [
                               {"total": {"extra": extra},
                                "extra_samples": ["videos/fixture.strm"] if extra else []},
                               {"total": {"extra": extra_after}, "extra_samples": []}
                           ]))),
                   clean_library_silent=clean, log_utils=Mock(),
                   time=SimpleNamespace(time=lambda: 100, monotonic=lambda: 20), _hours_to_secs=lambda h: h*3600,
                   _task_mark_failure=Mock(), _task_mark_success=mark)
        outcome = env["_run_library_clean"](Monitor(), client)
        return outcome, clean, mark, env

    def test_client_catalog_gate(self):
        outcome, clean, mark, env = self.scenario("completed", extra=1, ready=False)
        self.assertFalse(outcome)
        clean.assert_not_called()
        mark.assert_not_called()

    def test_client_local_cleanup_independent_of_mount(self):
        outcome, clean, mark, env = self.scenario(
            "completed", extra=1, mounted=False, probe=None)
        self.assertTrue(outcome)
        clean.assert_called_once_with(directory="/storage/videos")
        mark.assert_called_once_with("clean")

    def test_client_unverified_inventory_blocks_cleanup(self):
        outcome, clean, mark, env = self.scenario(
            "completed", extra=1, inventory_error=True)
        self.assertFalse(outcome)
        clean.assert_not_called()
        mark.assert_not_called()

    def test_client_remaining_extra_is_not_success(self):
        outcome, clean, mark, env = self.scenario(
            "completed", extra=1, extra_after=1)
        self.assertFalse(outcome)
        clean.assert_called_once_with(directory="/storage/videos")
        mark.assert_not_called()
        self.assertTrue(env["_clean_pending"])

    def test_storage_probe_distinguishes_removed_folder_from_offline_root(self):
        with tempfile.TemporaryDirectory() as directory:
            mount = Path(directory) / "mount"
            mount.mkdir()
            root = Path(directory) / "gate"
            env = load("_check_clean_storage",
                       REQUIRED_RCLONE_MOUNTS=[("fixture", str(mount))],
                       fuse_probe=SimpleNamespace(run=lambda request, timeout: fuse_probe.run(request, timeout, root, online=lambda: True)),
                       quiesce=SimpleNamespace(ROOT=root), storage_observation=Mock(), LIST_TIMEOUT=2)
            path = str(mount / "removed" / "season" / "episode.strm")
            self.assertIs(env["_check_clean_storage"]([path], Monitor()), True)
            mount.rmdir()
            self.assertIsNone(env["_check_clean_storage"]([path], Monitor()))

    def test_no_changes_does_not_schedule_a_full_cleanup(self):
        for client in (False, True):
            outcome, clean, mark, env = self.scenario("completed", client=client)
            self.assertTrue(outcome)
            clean.assert_not_called()
            mark.assert_not_called()

    def test_unavailable_mount_preserves_pending_data(self):
        outcome, clean, mark, env = self.scenario("completed", probe=None, extra=1, client=False)
        self.assertFalse(outcome)
        clean.assert_not_called()
        mark.assert_not_called()

    def test_unconfirmed_cleanup_blocks_followup_and_preserves_pending(self):
        for status in ("unknown", "failed", "cancelled", "retry", "unavailable"):
            outcome, clean, mark, env = self.scenario(status, extra=1)
            self.assertFalse(outcome)
            clean.assert_called_once()
            mark.assert_not_called()
            self.assertTrue(env["_clean_pending"])

    def test_confirmed_cleanup_advances_success_only(self):
        for client in (False, True):
            outcome, clean, mark, env = self.scenario("completed", probe=True, extra=1, client=client)
            self.assertTrue(outcome)
            clean.assert_called_once()
            mark.assert_called_once_with("clean")
            self.assertFalse(env["_clean_pending"])
