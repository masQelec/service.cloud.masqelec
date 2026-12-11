import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import pvr_iptv_limit as limit
from lib import tvheadend_backup, tvheadend_lifecycle


MANAGED = "1" * 32
OTHER = "2" * 32


class IptvLimitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "tvheadend"
        self.archive = self.root / "originals"
        self.networks = self.config / "input/iptv/networks"

    def network(self, value, *, uuid=MANAGED, url=limit.playlist.PLAYLIST_URL):
        path = self.networks / uuid / "config"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"class": limit.CLASS, "url": url, "enabled": False,
                "networkname": "Canales", "keep": {"nested": [1, "canal"]}}
        if value is not None:
            data["max_streams"] = value
        path.write_text(json.dumps(data))
        path.chmod(0o600)
        return path, data

    def fake_api(self, path, data, *, persist=True, apply=True):
        effective = dict(data)

        def get(endpoint, query=None, **_):
            if endpoint.endswith("/grid"):
                values = [{"uuid": MANAGED, "url": data["url"]}]
                return True, 200, {"entries": values, "total": len(values)}, ""
            props = [{"id": key, "value": effective[key]}
                     for key in ("url", "max_streams") if key in effective]
            return True, 200, {"entries": [{"uuid": MANAGED, "class": limit.CLASS, "params": props}]}, ""

        def save(endpoint, form, **_):
            self.assertEqual(endpoint, "idnode/save")
            self.assertEqual(json.loads(form["node"]), {"uuid": MANAGED, "max_streams": 5})
            if apply:
                effective["max_streams"] = 5
            if persist:
                path.write_text(json.dumps(dict(data, max_streams=5)))
            return True, 200, "{}"

        return get, Mock(side_effect=save)

    def test_api_matrix_and_idempotence(self):
        for value in (None, 0, 1, 2, 3, 4, 5, 6, 100, -1, "5", 5.0, False):
            with self.subTest(value=value):
                path, data = self.network(value)
                get, post = self.fake_api(path, data)
                before = path.read_bytes()
                intended = 5
                unchanged = type(value) is int and value == intended
                expected = "IPTV_LIMIT_VERIFIED" if unchanged else "IPTV_LIMIT_APPLIED"
                self.assertEqual(limit.online(get, post, config=self.config), expected)
                if unchanged:
                    post.assert_not_called()
                    self.assertEqual(path.read_bytes(), before)
                else:
                    post.assert_called_once()
                self.assertEqual(json.loads(path.read_bytes()), dict(data, max_streams=intended))
                self.assertEqual(limit.online(get, post, config=self.config), "IPTV_LIMIT_VERIFIED")
                self.assertEqual(post.call_count, int(not unchanged))

    def test_native_save_omits_iptv_class_and_offline_loader_recognizes_url(self):
        path, data = self.network(0)
        get, _ = self.fake_api(path, data, persist=False)
        read = get
        saved = dict(data, max_streams=5)
        del saved["class"]

        def update(endpoint, form, **_):
            path.write_text(json.dumps(saved))
            return True, 200, "{}"

        def get(endpoint, **kwargs):
            result = read(endpoint, **kwargs)
            if path.exists() and "class" not in json.loads(path.read_bytes()) and endpoint == "idnode/load":
                result[2]["entries"][0]["params"][-1]["value"] = 5
            return result

        self.assertEqual(limit.online(get, update, config=self.config), "IPTV_LIMIT_APPLIED")
        self.assertEqual(json.loads(path.read_bytes()), saved)
        path.write_text(json.dumps(dict(saved, max_streams=0)))
        self.assertEqual(limit.offline(self.config, self.archive, lambda: True), "IPTV_LIMIT_OFFLINE_APPLIED")
        self.assertEqual(json.loads(path.read_bytes()), saved)

    def test_api_requires_effective_and_persisted_value(self):
        for apply, persist, status in (
            (True, False, "DEFERRED_IPTV_LIMIT_PERSISTENCE"),
            (False, True, "DEFERRED_IPTV_LIMIT_READBACK"),
        ):
            path, data = self.network(0)
            get, post = self.fake_api(path, data, apply=apply, persist=persist)
            self.assertEqual(limit.online(get, post, config=self.config, wait=lambda _: None), status)

    def test_unavailable_api_never_edits_local_config(self):
        path, _ = self.network(0)
        original = path.read_bytes()
        for code in (0, 401, 503):
            with self.subTest(code=code):
                post = Mock()
                result = limit.online(Mock(return_value=(False, code, None, "")), post, config=self.config)
                self.assertEqual(result, "DEFERRED_IPTV_LIMIT_API")
                post.assert_not_called()
                self.assertEqual(path.read_bytes(), original)

    def test_offline_changes_one_field_and_preserves_original_and_other_resources(self):
        path, data = self.network(0)
        other, _ = self.network(0, uuid=OTHER, url="file:///independent.m3u")
        original = path.read_bytes()
        unrelated = other.read_bytes()
        sentinel = self.config / "dvr-timers"
        sentinel.write_bytes(b"timer")
        mux = path.parent / "muxes"
        mux.mkdir()
        (mux / "existing").write_bytes(b"mux")
        self.assertEqual(limit.offline(self.config, self.archive, lambda: True), "IPTV_LIMIT_OFFLINE_APPLIED")
        self.assertEqual(json.loads(path.read_bytes()), dict(data, max_streams=5))
        self.assertEqual(other.read_bytes(), unrelated)
        self.assertEqual(sentinel.read_bytes(), b"timer")
        self.assertEqual((mux / "existing").read_bytes(), b"mux")
        saved = self.archive / (MANAGED + ".json")
        self.assertEqual(saved.read_bytes(), original)
        last_write = path.stat().st_mtime_ns
        self.assertEqual(limit.offline(self.config, self.archive, lambda: True), "IPTV_LIMIT_VERIFIED")
        self.assertEqual(path.stat().st_mtime_ns, last_write)
        self.network(14)
        self.assertEqual(limit.offline(self.config, self.archive, lambda: True), "IPTV_LIMIT_OFFLINE_APPLIED")
        self.assertEqual(saved.read_bytes(), original)

    def test_offline_refuses_running_process_and_lost_quiescence(self):
        path, _ = self.network(0)
        original = path.read_bytes()
        with self.assertRaisesRegex(tvheadend_backup.BackupError, "SERVICE_STOP_NOT_CONFIRMED"):
            limit.offline(self.config, self.archive, lambda: False)
        verify = Mock(side_effect=[True, True, False])
        with self.assertRaisesRegex(tvheadend_backup.BackupError, "SERVICE_STOP_NOT_CONFIRMED"):
            limit.offline(self.config, self.archive, verify)
        self.assertEqual(path.read_bytes(), original)

    def test_prestart_requires_own_systemd_window_and_no_tvh_process(self):
        state = {"ActiveState": "activating", "SubState": "start-pre",
                 "MainPID": "0", "ControlPID": str(os.getpid())}
        with patch.object(limit.install, "properties", return_value=state):
            self.assertTrue(limit.prestart_context(processes=lambda: ()))
            self.assertFalse(limit.prestart_context(processes=lambda: (402,)))
        with patch.object(limit.install, "properties", return_value=dict(state, ControlPID="0")):
            self.assertFalse(limit.prestart_context(processes=lambda: ()))
        with patch.object(limit.install, "properties", return_value=dict(state, MainPID="402")):
            self.assertFalse(limit.prestart_context(processes=lambda: ()))

    def test_prestart_serializes_with_playlist_and_recovers_without_api(self):
        self.network(0)
        root = self.root / "tvheadend-update"
        with patch.object(limit.boot, "TRANSACTION_ROOT", root),                 patch.object(limit.boot, "ACTIVE_CONFIG", self.config),                 patch.object(limit.install, "is_coreelec_root", return_value=True),                 patch.object(limit, "prestart_context", return_value=True):
            with tvheadend_lifecycle.Lifecycle(root).locked():
                with self.assertRaisesRegex(tvheadend_lifecycle.LifecycleError, "LIFECYCLE_BUSY"):
                    limit.prestart()
            self.assertEqual(limit.prestart(), "IPTV_LIMIT_OFFLINE_APPLIED")

    def test_systemd_install_reloads_once_and_never_starts_or_stops_unit(self):
        dropin = self.root / (limit.boot.TVH_UNIT + ".d") / limit.DROPIN
        loaded = {"DropInPaths": str(dropin), "NeedDaemonReload": "no", "LoadState": "loaded"}
        ctl = Mock()
        with patch.object(limit.install, "is_coreelec_root", return_value=True),                 patch.object(limit.install, "properties", side_effect=[dict(loaded, DropInPaths=""), loaded, loaded]):
            limit.ensure_prestart(folder=self.root, ctl=ctl)
            limit.ensure_prestart(folder=self.root, ctl=ctl)
        self.assertEqual(dropin.read_bytes(), limit.UNIT)
        ctl.assert_called_once_with("daemon-reload")
