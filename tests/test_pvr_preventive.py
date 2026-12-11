import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from lib import dvr_storage_probe, pvr_config, pvr_dvr as dvr, pvr_incidents as incidents
from lib import pvr_monitor as monitor, pvr_telemetry as metrics


DVR = "1" * 32
OTHER = "2" * 32
NOW = 100000


def rpc(_):
    return '{"jsonrpc":"2.0","id":1,"result":[]}'


def response(rows, total=None):
    return True, 200, {"entries": rows, "total": len(rows) if total is None else total}, ""


class DvrTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "dvr/config" / DVR
        self.path.parent.mkdir(parents=True)
        self.storage = "/"
        self.timeline = []
        self.probe = Mock(return_value={"state": "disponible", "available": 300})
        self.post = Mock(side_effect=self.save)
        self.config = {"storage": self.storage, "profile": OTHER, "enabled": True}
        self.path.write_text(json.dumps(self.config))
        self.path.chmod(0o600)

    def api(self, endpoint, **options):
        self.assertLessEqual(options["timeout_s"], 1.5)
        if endpoint == "dvr/config/grid":
            return response([{"uuid": DVR, "enabled": True, "name": ""},
                             {"uuid": OTHER, "enabled": True, "name": "Custom"}])
        if endpoint == "idnode/load":
            self.assertEqual(options["query"]["uuid"], DVR)
            params = [{"id": name, "value": val} for name, val in
                      (("name", ""), ("enabled", True), ("storage", self.storage)) if val is not None]
            return response([{"class": dvr.DVR_CLASS, "uuid": DVR, "params": params}])
        if endpoint == "dvr/entry/grid_upcoming":
            return response(self.timeline)
        raise AssertionError(endpoint)

    def save(self, endpoint, form, **options):
        self.assertEqual(endpoint, "idnode/save")
        self.assertLessEqual(options["timeout_s"], 1.5)
        node = json.loads(form["node"])
        self.assertEqual(node, {"uuid": DVR, "storage": dvr.DESTINATION})
        self.storage = node["storage"]
        return True, 200, "{}"

    def run_repair(self, unsafe=lambda: False, rpc_call=rpc, uid=None):
        return dvr.repair(self.api, self.post, rpc_call, profile=dvr.load_profile(self.api),
                          config=self.root, uid=os.geteuid() if uid is None else uid,
                          unsafe=unsafe, probe_path=self.probe, now=lambda: NOW)

    def test_root_empty_and_missing_then_readback_without_repeat_write(self):
        for value in ("/", "", None):
            with self.subTest(value=value):
                self.post.reset_mock()
                self.storage = value
                disk = {key: val for key, val in self.config.items() if key != "storage"}
                if value is not None:
                    disk["storage"] = value
                self.path.write_text(json.dumps(disk))
                self.assertEqual(self.run_repair(), "DVR_GUARDADO")
                self.assertEqual(self.run_repair(), "DVR_PERSISTENCIA_PENDIENTE")
                self.post.assert_called_once()
                self.path.write_text(json.dumps(dict(self.config, storage=dvr.DESTINATION)))
                self.assertEqual(self.run_repair(), "DVR_CORRECTO")

    def test_custom_path_with_old_root_on_disk_is_preserved(self):
        for path in ("/var/media/usb/recordings", "/storage/mine", "/share/recordings"):
            self.storage = path
            self.assertEqual(self.run_repair(), "DVR_CORRECTO")
        self.probe.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual(json.loads(self.path.read_text()), self.config)

    def test_recording_and_imminent_deadline_are_excluded(self):
        for row in ({"sched_status": "recording"}, {"sched_status": "recordingError"},
                    {"sched_status": "scheduled", "enabled": True, "start_real": NOW + 900},
                    {"sched_status": "unknown"}):
            self.timeline = [row]
            self.assertEqual(self.run_repair(), "DVR_ACTIVIDAD_PENDIENTE")
        self.probe.assert_not_called()
        self.post.assert_not_called()

    def test_recheck_closes_activity_and_concurrent_edit_windows(self):
        self.probe.side_effect = lambda *a, **k: self.timeline.append({"sched_status": "recording"}) or {
            "state": "disponible", "available": 300}
        self.assertEqual(self.run_repair(), "DVR_ACTIVIDAD_PENDIENTE")
        self.timeline = []
        def change_path(*_args, **_kwargs):
            self.storage = "/external"
            return {"state": "disponible", "available": 300}
        self.probe.side_effect = change_path
        self.assertEqual(self.run_repair(), "DVR_ACTIVIDAD_PENDIENTE")
        self.post.assert_not_called()

    def test_writes_refused_for_read_only_full_wrong_user_or_pending_job(self):
        self.assertEqual(self.run_repair(unsafe=lambda: True), "DVR_PERMISOS_PENDIENTES")
        self.assertEqual(self.run_repair(uid=os.geteuid() + 1), "DVR_PERMISOS_PENDIENTES")
        for value in ({"state": "solo lectura"}, {"state": "disponible", "available": 0}):
            self.probe.return_value = value
            self.assertEqual(self.run_repair(), "DVR_DESTINO_PENDIENTE")
        self.post.assert_not_called()

    def test_api_unavailable_and_incomplete_grid_are_unknown(self):
        unavailable = Mock(return_value=(False, 0, None, ""))
        self.assertEqual(dvr.recording_status(unavailable, NOW), (None, None, None))
        with self.assertRaises(pvr_config.ConfigError):
            dvr.load_profile(unavailable)
        self.assertEqual(dvr.recording_status(Mock(return_value=response([], 200)), NOW), (None, None, None))

    def test_mount_is_required_for_usb_and_system_storage(self):
        table = {"/": ("1", ["rw"]), "/storage": ("2", ["rw"])}
        with patch.object(dvr_storage_probe, "mounts", return_value=table):
            self.assertEqual(dvr_storage_probe.inspect("/media/usb/recordings")["state"], "desconectado")
            self.assertEqual(dvr_storage_probe.inspect("/storage/mnt/usb")["state"], "desconectado")
            self.assertEqual(dvr_storage_probe.inspect("/storage/custom", "previous")["state"], "desconectado")
        with patch.object(dvr_storage_probe, "mounts", return_value={"/": ("1", ["rw"])}):
            self.assertEqual(dvr_storage_probe.inspect("/storage")["state"], "desconectado")


class TelemetryTests(unittest.TestCase):
    def test_unit_supports_missing_optional_counter(self):
        self.assertEqual(metrics.unit(lambda *_: "MainPID=5\nActiveState=active\n"),
                         {"MainPID": "5", "ActiveState": "active"})

    def test_planned_and_unplanned_restarts_counter_reset_and_boot(self):
        history, change = monitor.count_restarts(None, "boot", 0, NOW, False)
        self.assertFalse(change)
        history, change = monitor.count_restarts(history, "boot", 2, NOW + 60, True)
        self.assertFalse(change)
        self.assertEqual(history["unexpected"], 0)
        history, change = monitor.count_restarts(history, "boot", 4, NOW + 120, False)
        self.assertTrue(change)
        self.assertEqual(history["window"], 2)
        history, change = monitor.count_restarts(history, "boot", 0, NOW + 960, False)
        self.assertFalse(change)
        self.assertEqual(history["unexpected"], 2)
        history, change = monitor.count_restarts(history, "boot", 0, NOW + 1021, False)
        self.assertEqual(history["window"], 0)
        value, change = monitor.count_restarts(history, "new", 3, NOW + 1090, False)
        self.assertEqual(value["unexpected"], 0)
        self.assertFalse(change)

    def test_virtual_memory_policy_differs_by_arch_and_tracks_pid(self):
        for target, result in (("Amlogic-ng.arm", True), ("Amlogic-ne.aarch64", False)):
            policy = metrics.MemoryTrend()
            for index in range(6):
                proc = metrics.Process(1, 200, 300, "user", 40000, 3000000 + index * 50000,
                                       100, 4, 0, Path("/tvheadend"))
                outcome = policy.observe(target, proc, 500000, 1000000, 5)
            self.assertIs(outcome, result)
            proc.start += 1
            self.assertIsNone(policy.observe(target, proc, 500000, 1000000, 5))

    def test_rss_under_pressure_and_stable_five_streams(self):
        for increment, result in ((0, False), (24000, True)):
            policy = metrics.MemoryTrend()
            for index in range(6):
                proc = metrics.Process(2, 200, 300, "factory", 30000 + index * increment,
                                       400000, 100, 20, 0, Path("/tvheadend"))
                outcome = policy.observe("Amlogic-ne.aarch64", proc, 90000, 1000000, 5)
            self.assertIs(outcome, result)

    def test_space_checks_compute_both_absolute_and_percentage(self):
        for free, total, expected in ((10, 100, "bajo"), (5, 100, "crítico"), (11, 100, "normal"),
                                      (1, 2, "bajo"), (0, 100, "crítico")):
            scale = 1024**3
            self.assertEqual(metrics.storage_severity(
                {"state": "disponible", "total": total * scale, "available": free * scale}), expected)
        self.assertIsNone(metrics.storage_severity({"state": "solo lectura"}))
        self.assertEqual(metrics.storage_severity({"state": "lleno"}), "crítico")

    def test_inventory_and_error_fields_distinguish_zero_and_unknown(self):
        def api(endpoint, **kwargs):
            if endpoint == "mpegts/network/grid":
                return response([{"url": metrics.pvr_playlist_convergence.PLAYLIST_URL, "max_streams": 5}])
            if endpoint == "channel/grid":
                return response([])
            return False, 0, None, ""
        counts, limit = metrics.inventory(api, lambda: False)
        self.assertEqual(counts["canales"], 0)
        self.assertIsNone(counts["EPG"])
        self.assertEqual(limit, "5 verificado en TVH")
        fail = Mock(return_value=response([{"stop_real": NOW - 1, "sched_status": "completedError"},
                                           {"stop_real": NOW - 1, "sched_status": "completedError",
                                            "errorcode": 300}]))
        self.assertEqual(metrics.recent_recording_errors(fail, NOW), 1)


class IncidentTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "incidents.json"
        self.now = NOW
        self.journal = incidents.Incidents(self.path, now=lambda: self.now)
        self.addCleanup(self.journal.close)
        self.assertTrue(self.journal.acquire())

    def vote(self, value, muted=False):
        return self.journal.update({}, {"api": value}, muted=muted)

    def test_persistent_suppression_notification_recovery_and_silence(self):
        for _ in range(5):
            self.assertEqual(self.vote(True, muted=True), [])
        self.assertEqual(self.vote(True), [])
        self.assertEqual(self.vote(True), [])
        self.assertEqual(self.vote(True)[0][:2], ("api", False))
        self.journal.release_delivery()
        self.assertEqual(self.journal.pending(), 1)
        self.assertIsNone(self.journal.pending())
        self.journal.close()
        self.assertTrue(self.journal.acquire())
        self.assertEqual(self.vote(True), [])
        self.assertEqual(self.vote(None), [])
        self.assertEqual(self.vote(False), [])
        self.assertEqual(self.vote(False)[0][:2], ("api", True))
        self.journal.release_delivery()
        self.assertEqual(self.journal.pending(), None)
        self.now += incidents.SILENCE + 1
        self.assertEqual(self.journal.pending(), 2)
        self.journal.delivered(1)
        self.assertEqual(self.journal.state["pending"], 2)
        self.journal.delivered(2)
        self.assertNotIn("pending", json.loads(self.path.read_bytes()))
        self.assertEqual([self.vote(True), self.vote(True), self.vote(True)][-1][0][:2], ("api", False))

    def test_two_workers_cannot_hold_monitor_ownership(self):
        other = incidents.Incidents(self.path)
        self.addCleanup(other.close)
        self.assertFalse(other.acquire())
        self.journal.close()
        self.assertTrue(other.acquire())

    def test_full_storage_does_not_lose_notification_in_memory(self):
        with patch.object(incidents.pvr_native_playlist, "write_receipt", side_effect=OSError):
            self.assertEqual(self.vote(True), [])
            self.assertEqual(self.vote(True), [])
            self.assertEqual(self.vote(True)[0][:2], ("api", False))
        self.now += 301
        self.vote(True)
        self.assertTrue(json.loads(self.path.read_bytes())["causes"]["api"]["active"])

    def test_recovery_uses_existing_transport_as_information(self):
        logs, alerts = Mock(), Mock()
        incidents.announce(logs, alerts, [("api", True, incidents.RECOVERY["api"])])
        self.assertEqual(alerts.offer_recovery.call_args.args[0].level, "INFO")
        logs.resolved.assert_called_once_with("PVR", "preventivo-api")
