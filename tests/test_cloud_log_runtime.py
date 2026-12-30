# -*- coding: utf-8 -*-

from contextlib import nullcontext
import importlib.util
import json
import os
import sys
import tempfile
import threading
import types
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

import lib

ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class CloudLogRuntimeTests(unittest.TestCase):

    def setUp(self):

        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)

        xbmc = types.ModuleType("xbmc")
        xbmc.LOGDEBUG = 0
        xbmc.LOGINFO = 1
        xbmc.LOGWARNING = 2
        xbmc.LOGERROR = 4
        xbmc.log = Mock()

        gui = types.ModuleType("xbmcgui")
        gui.NOTIFICATION_INFO = "info"

        vfs = types.ModuleType("xbmcvfs")
        vfs.translatePath = lambda value: value
        vfs.exists = os.path.exists
        vfs.mkdirs = os.makedirs

        utils = types.ModuleType("lib.utils")
        utils.ADDON_ID = "service.cloud.masqelec"
        utils.ADDON_NAME = "Cloud masQelec"

        utils.addon = Mock()
        utils.addon.getAddonInfo.side_effect = {
            "id": utils.ADDON_ID,
            "name": utils.ADDON_NAME,
            "profile": str(self.root),
        }.__getitem__
        utils.addon.getSettingBool.return_value = True

        addon_api = types.ModuleType("xbmcaddon")
        addon_api.Addon = Mock(return_value=utils.addon)

        mocks = patch.dict(sys.modules, {
            "xbmc": xbmc,
            "xbmcaddon": addon_api,
            "xbmcgui": gui,
            "xbmcvfs": vfs,
            "lib.utils": utils,
        })

        mocks.start()
        self.addCleanup(mocks.stop)

        parent = patch.object(
            lib, "utils", utils, create=True
        )

        parent.start()
        self.addCleanup(parent.stop)

        spec = importlib.util.spec_from_file_location(
            "cloud_log_runtime_test",
            ROOT / "lib/log_utils.py",
        )

        self.logs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.logs)

        addon_api.Addon.assert_called_once_with(
            id="service.cloud.masqelec"
        )

        self.active = Path(self.logs.LOG_FILE)
        self.xbmc = xbmc
        self.utils = utils
        # device_utils now resolves log_utils at call time, not only import.
        parent_logs = patch.object(lib, "log_utils", self.logs, create=True)
        parent_logs.start()
        self.addCleanup(parent_logs.stop)

    def test_debug_excluded_from_cloud_log(self):

        self.logs.write_log("DEBUG_MESSAGE", "DEBUG")

        self.assertFalse(self.active.exists())

        self.logs.write_log("INFO_MESSAGE")

        self.assertNotIn(
            "DEBUG_MESSAGE", self.active.read_text()
        )

        self.assertIn(
            "INFO_MESSAGE", self.active.read_text()
        )

    def test_kodi_log_levels(self):

        for level, expected in (
            ("DEBUG", 0),
            ("INFO", 1),
            ("WARNING", 2),
            ("ERROR", 4),
        ):

            self.assertEqual(
                self.logs.kodi_loglevel(level),
                expected,
            )

    def test_concurrent_writes(self):

        self.active.write_text("OLD_SESSION\n")
        self.active.chmod(0o600)

        self.logs.start_service_log()

        previous = Path(str(self.active) + ".1")
        self.assertEqual(previous.read_text(), "OLD_SESSION\n")

        def writer(index):

            for number in range(100):

                self.logs.write_log(
                    f"THREAD={index} MESSAGE={number}"
                )

        threads = [
            threading.Thread(
                target=writer, args=(i,)
            )
            for i in range(8)
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        lines = self.active.read_text().splitlines()

        self.assertEqual(len(lines), 800)

        self.assertEqual(
            len({
                line.split("THREAD=", 1)[1]
                for line in lines
            }),
            800,
        )

        self.assertNotIn(
            "OLD_SESSION", self.active.read_text()
        )

    def test_snapshot_is_stable(self):

        self.logs.write_log("BEFORE")

        snapshot = Path(
            self.logs.create_log_snapshot()
        )

        self.addCleanup(snapshot.unlink)

        before = snapshot.read_bytes()

        self.logs.write_log("AFTER")

        self.assertEqual(
            snapshot.read_bytes(), before
        )

        self.assertIn(
            b"AFTER", self.active.read_bytes()
        )

        self.assertEqual(
            snapshot.stat().st_mode & 0o777,
            0o600,
        )

    def test_missing_log_returns_none(self):

        self.assertIsNone(
            self.logs.create_log_snapshot()
        )

    def test_disabled_file_logging(self):

        self.utils.addon.getSettingBool.return_value = False

        self.logs.write_log("NOT_PERSISTED")

        self.assertFalse(self.active.exists())

        self.xbmc.log.assert_called_once()


    def test_format_does_not_promote_quoted_error_or_duplicate_module(self):

        from lib import log_records

        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.write_log("[PVR] [PVR] Cita [ERROR] de otro servicio.", module="PVR")
        self.logs.write_log("Aviso recuperable.", "WARNING", module="REPORT")
        sink.offer.assert_not_called()

        entries = self.active.read_text().splitlines()
        event = log_records.parse(entries[0])
        self.assertEqual(event.level, "INFO")
        self.assertEqual(event.module, "PVR")
        self.assertEqual(event.message, "Cita [ERROR] de otro servicio.")
        self.assertIn("[Cloud masQelec] [PVR]", self.xbmc.log.call_args_list[0].args[0])

    def test_fixed_columns_and_legacy_parser(self):
        from lib import log_records

        for level, module in (("INFO", "SYSTEM"), ("WARNING", "PVR"), ("ERROR", "TELEGRAM")):
            event = log_records.record("Mensaje", level, module)
            self.assertEqual(event.line()[43:], "Mensaje")
            self.assertEqual(log_records.parse(event.line()), event)
            self.assertEqual(log_records.parse(
                f"[{event.timestamp}] [{level}] [{module}] Mensaje"
            ), event)

    def test_private_reports_and_alerts_copy_live_log_bytes(self):
        self.logs.start_service_log()
        identity = "nodo 012345abcd · IP 192.0.2.1 · MAC 02:de:ad:be:ef:01"
        self.logs.write_local_network(identity)
        self.xbmc.log.assert_not_called()
        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.write_log("Fallo de prueba password=ocultar token=secreto", "ERROR", module="PVR")
        event = sink.offer.call_args.args[0]
        for records in ((), (event,)):
            snapshot = Path(self.logs.create_log_snapshot(alert_records=records))
            self.addCleanup(snapshot.unlink)
            self.assertEqual(snapshot.read_bytes(), self.active.read_bytes())
            text = snapshot.read_text()
            self.assertIn(identity, text)
            self.assertNotIn("ocultar", text)
            self.assertNotIn("secreto", text)

    def test_report_uses_stable_network_name_and_physical_mac(self):
        from lib import log_records
        self.logs.set_report_identity(log_records.ReportIdentity("Réd / privada", "06:62:30:51:26:70", "eth0"))
        self.assertEqual(self.logs.report_filename(), "Red_privada_066230512670_service.log")
        self.assertEqual(self.logs.report_filename(), "Red_privada_066230512670_service.log")
        self.assertFalse((self.root / "report-id").exists())

    def test_report_counts_are_frozen(self):
        self.logs.start_service_log()
        self.logs.write_local_network("Laboratorio · nodo 012345abcd")
        self.logs.write_log("Aviso anterior", "WARNING")
        snapshot = Path(self.logs.create_log_snapshot(startup_summary=True))
        self.addCleanup(snapshot.unlink)
        self.assertEqual(snapshot.read_bytes(), self.active.read_bytes())
        self.logs.write_log("Aviso posterior", "WARNING")
        contents = snapshot.read_text()
        self.assertIn("0 errores y 1 advertencia", contents)
        self.assertNotIn("Aviso posterior", contents)
        self.assertIn("012345abcd", contents)

    def test_mqc2_uses_closed_human_messages_and_alerts_only_real_errors(self):
        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.mqc2_status("blocked_local_health", "refresh_rotated")
        self.logs.mqc2_status("blocked_local_health", "refresh_rotated")
        self.logs.mqc2_status("blocked_repository_changed")
        self.logs.mqc2_status("unexpected-private-token")
        sink.offer.assert_not_called()
        self.logs.mqc2_status("blocked_readback_mismatch")
        self.logs.mqc2_status("blocked_readback_mismatch")
        self.logs.mqc2_status("unchanged")
        sink.offer.assert_called_once()
        sink.resolve.assert_called_once_with("RCLONE", "mqc2-master")
        local = self.active.read_text()
        self.assertEqual(local.count("renovaron las credenciales"), 1)
        self.assertNotIn("unexpected-private-token", local)
        self.assertIn("cambió la revisión del repositorio", local)
        self.assertIn("copia publicada difiere", local)

    def test_startup_network_inventory_uses_only_public_local_fields(self):
        spec = importlib.util.spec_from_file_location("network_runtime_test", ROOT / "lib/device_utils.py")
        device = importlib.util.module_from_spec(spec)
        with patch.object(lib, "system_utils", Mock(), create=True), patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(device)
        commands = {
            ("ip", "route", "show", "default"): "default via 192.0.2.254 dev eth0",
            ("ip", "addr", "show"): "2: eth0: <UP>\n    inet 192.0.2.1/24\n"
                                    "3: wlan0: <UP>\n    inet6 2001:db8::1/64",
            ("zerotier-cli", "-j", "info"): json.dumps({
                "address": "012345abcd", "online": True, "identitySecret": "private-key-material",
            }),
            ("zerotier-cli", "-j", "listnetworks"): json.dumps([{
                "nwid": "abcdef0123456789", "name": "Laboratorio", "status": "OK",
                "portDeviceName": "zt7", "assignedAddresses": ["198.51.100.2/24"], "mac": "02:de:ad:be:ef:01",
                "secret": "private-key-material",
            }]),
        }
        with patch.object(device, "_local_command", side_effect=lambda *cmd: commands.get(cmd, "")), \
                patch.object(device.socket, "gethostname", return_value="laboratorio"), \
                patch.object(device.shutil, "which", return_value="zerotier-cli"):
            identity = device.log_network_inventory({"eth0": "02deadbeef02"}, {})
            self.assertEqual(identity.filename(), "Laboratorio_02deadbeef02_service.log")
        content = self.active.read_text()
        for value in ("laboratorio", "salida por eth0", "Ethernet (eth0)", "WiFi (wlan0)", "192.0.2.1",
                      "2001:db8::1", "012345abcd", "abcdef0123456789", "198.51.100.2", "02:de:ad:be:ef:01"):
            self.assertIn(value, content)
        self.assertNotIn("private-key-material", content)

    def test_identity_survives_authorization_changes_and_rejects_clones(self):
        spec = importlib.util.spec_from_file_location("network_runtime_test", ROOT / "lib/device_utils.py")
        device = importlib.util.module_from_spec(spec)
        with patch.object(lib, "system_utils", Mock(), create=True), patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(device)
        mac = "0662307190cb"
        node = "012345abcd"
        network = "abcdef0123456789"
        other = "fedcba9876543210"
        label = "CS905X330800186"
        directory = self.root

        self.assertEqual(device._report_name(directory, mac, node, "", {network: "ACCESS_DENIED"}, {}),
                         ("Equipo", "provisional"))
        self.assertEqual(device._report_name(directory, mac, node, "", {network: "OK", other: "OK"},
                                             {network: label, other: "Otra red"}), ("Equipo", "provisional"))
        self.assertEqual(device._report_name(directory, mac, node, network, {network: "OK"}, {network: label}),
                         (label, "observado"))
        for current_node, states in ((node, {network: "ACCESS_DENIED"}), ("", {}), (node, {other: "OK"})):
            name, source = device._report_name(directory, mac, current_node, other, states, {other: "Otra red"})
            self.assertEqual((name, source), (label, "recuperado"))
            self.assertEqual(device.log_records.ReportIdentity(name, mac, "eth0").filename(),
                             "CS905X330800186_0662307190cb_service.log")
        self.assertEqual(device._report_name(directory, mac, "012345aaaa", "", {}, {}),
                         ("Equipo", "provisional"))
        self.assertEqual(device._report_name(directory, "0662307190cc", node, "", {}, {}),
                         ("Equipo", "provisional"))

        renamed = label + "A"
        from lib import firmware_state
        with patch.object(firmware_state.os, "replace", side_effect=OSError("interrupted")):
            self.assertEqual(device._report_name(directory, mac, node, network, {network: "OK"}, {network: renamed}),
                             (renamed, "observado"))
        self.assertEqual(device._report_name(directory, mac, node, "", {}, {}), (label, "recuperado"))
        self.assertEqual(device._report_name(directory, mac, node, network, {network: "OK"}, {network: renamed}),
                         (renamed, "observado"))
        self.assertEqual(device._report_name(directory, mac, "", "", {}, {}), (renamed, "recuperado"))

    def test_r50_zerotier_cli_local_persisted_precedence_and_exact_report_name(self):
        spec = importlib.util.spec_from_file_location("network_runtime_test", ROOT / "lib/device_utils.py")
        device = importlib.util.module_from_spec(spec)
        with patch.object(lib, "system_utils", Mock(), create=True), patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(device)
        base = self.root / "zerotier" / "networks.d"
        base.mkdir(parents=True)
        network, other = "93afae59637c42ff", "1234567890abcdef"
        node, mac = "012345abcd", "0662307190cb"
        label = "CS905X330400278"
        local_file = base / (network + ".conf")
        public_file = base.parent / "identity.public"
        public_file.write_text(node + ":0:example-public-key")
        cli = {"online": True, "status": "OK", "name": label, "available": True}

        def command(*args):
            if args == ("ip", "addr", "show"):
                return "2: eth0: <UP>\n    inet 192.0.2.1/24\n"
            if cli["available"] and args[-1] == "info":
                return json.dumps({"address": node, "online": cli["online"]})
            if cli["available"] and args[-1] == "listnetworks":
                return json.dumps([{"nwid": network, "name": cli["name"], "status": cli["status"],
                                    "mac": "02:de:ad:be:ef:01"}])
            return ""

        def observe():
            config = device.get_zerotier_ids([base], require_unique=True)
            result = device.log_network_inventory({"eth0": mac, "wlan0": "00aa1111aaaa"},
                                                  config, profile=self.root, emit=False)
            self.logs.set_report_identity(result)
            return result
        with patch.object(device, "_local_command", side_effect=command), \
                patch.object(device.shutil, "which", return_value="zerotier-cli"):
            cli.update(available=False)
            provisional = observe()
            self.assertEqual(provisional.filename(), "Equipo_0662307190cb_service.log")
            self.logs.write_log("Informe de laboratorio")
            snapshot = self.logs.create_log_snapshot()
            self.addCleanup(os.unlink, snapshot)
            self.logs.archive_report(snapshot, provisional)
            local_file.write_text(f"n={label}\nnwid={network}\nC=contenido-privado")
            cli.update(status="ACCESS_DENIED", name="", available=True)
            self.assertEqual(observe().filename(), f"{label}_{mac}_service.log")
            self.assertIn("Red ZeroTier pendiente de autorización.", self.active.read_text())
            cli.update(available=False)
            self.assertEqual(observe().name, label)
            cli.update(available=True, online=False, name=label + "N")
            self.assertEqual(observe().name, label + "N")
            cli.update(available=False)
            self.assertEqual(observe().name, label + "N")
            local_file.unlink()
            public_file.unlink()
            identity = observe()
            self.assertEqual(identity.name, label + "N")
            local_file.write_text(f"n=Red distinta\nnwid={other}")
            self.assertEqual(observe().name, label + "N")
            old = self.root / "informes" / provisional.filename()
            initial = old.read_bytes()
            self.logs.archive_report(snapshot, provisional)
            self.logs.archive_report(snapshot, identity)
            self.logs.archive_report(snapshot, identity, incident=True)
            self.assertEqual(old.read_bytes(), initial)
            self.assertEqual((self.root / "informes" / identity.filename()).read_bytes(),
                             (self.root / "informes" / "incidencias" / identity.filename()).read_bytes())
            self.assertEqual(len(list((self.root / "informes").glob("Equipo*.log"))), 1)
            saved = (self.root / "zerotier-report-identity" / "identity.json").read_text()
            self.assertNotIn("contenido-privado", saved + self.active.read_text())

    def test_first_denied_name_persists_without_authorization_and_rejects_bad_names(self):
        spec = importlib.util.spec_from_file_location("network_runtime_test", ROOT / "lib/device_utils.py")
        device = importlib.util.module_from_spec(spec)
        with patch.object(lib, "system_utils", Mock(), create=True), patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(device)
        network, other = "93afae59637c42ff", "1234567890abcdef"
        node, mac = "012345abcd", "0662307190cb"
        for name in ("https://prueba.invalid/", "../../copia", other, "KodiELEC"):
            self.assertEqual(device._report_name(self.root, mac, node, network, {}, {network: name}),
                             ("Equipo", "provisional"))
        self.assertEqual(device._report_name(self.root, mac, node, "", {network: "ACCESS_DENIED", other: "OK"},
                                             {network: "Correcto", other: "Otra"}), ("Equipo", "provisional"))
        self.assertEqual(device._report_name(self.root, mac, node, network, {network: "ACCESS_DENIED"},
                                             {network: "Correcto"}), ("Correcto", "observado"))
        self.assertEqual(device._report_name(self.root, mac, "", "", {}, {}), ("Correcto", "recuperado"))
        self.assertEqual(device._report_name(self.root, mac, "0123450000", "", {}, {}), ("Equipo", "provisional"))
        self.assertIsNone(device.log_records.ReportIdentity("Correcto", mac, "zt0123").filename())

    def test_pvr_version_is_preserved_and_real_address_is_redacted(self):
        from lib import log_records
        line = log_records.record("Versiones: pvr.hts: 21.2.6.1 · destino 192.0.2.21", module="ADDONS")
        self.assertIn("pvr.hts: 21.2.6.1", log_records.parse(line.line()).message)
        self.assertNotIn("192.0.2.21", line.line())

    def test_disconnected_zerotier_without_ethernet_keeps_provisional_identity(self):
        spec = importlib.util.spec_from_file_location("network_runtime_test", ROOT / "lib/device_utils.py")
        device = importlib.util.module_from_spec(spec)
        with patch.object(lib, "system_utils", Mock(), create=True), patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(device)
        sysnet = self.root / "net"
        (sysnet / "wlan0" / "device").mkdir(parents=True)
        commands = {
            ("ip", "route", "show", "default"): "default via 192.0.2.254 dev wlan0",
            ("ip", "addr", "show"): "2: wlan0: <UP>\n    inet 192.0.2.1/24",
            ("zerotier-cli", "-j", "info"): '{"online":false}',
            ("zerotier-cli", "-j", "listnetworks"): '[{"nwid":"abcdef0123456789","name":"No usarse","status":"OK","mac":"02:ff:ff:ff:ff:ff"}]',
        }
        with patch.object(device, "_local_command", side_effect=lambda *cmd: commands.get(cmd, "")), \
                patch.object(device.shutil, "which", return_value="zerotier-cli"), \
                patch.object(device.socket, "gethostname", return_value="Equipo WiFi"), \
                patch.object(device, "Path", side_effect=lambda _: sysnet):
            identity = device.log_network_inventory({"eth0": "unknown_mac", "wlan0": "02deadbeef01"}, {})
        self.assertIsNone(identity.filename())
        self.assertEqual(identity.name, "Equipo")

    def test_multiline_secrets_redacted_before_each_destination(self):

        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.write_log(
            "URL https://usuario:clave-secreta@servidor.invalid/?token=m3u-secreta\n"
            'Access_token="oauth-secreto"\nCookie: a=sesión-secreta; b=otra-sesión\n'
            "Authorization: Bearer cabecera-secreta\nTelegram 987654321:este-token-es-secreto-123",
            "ERROR", module="NETWORK",
        )
        file_text = self.active.read_text()
        self.assertEqual(len(file_text.splitlines()), 1)
        for text in (file_text, self.xbmc.log.call_args.args[0], sink.offer.call_args.args[0].message):
            for value in ("clave-secreta", "m3u-secreta", "oauth-secreto", "sesión-secreta",
                          "otra-sesión", "cabecera-secreta", "este-token-es-secreto"):
                self.assertNotIn(value, text)
        self.assertEqual(sink.offer.call_count, 1)

    def test_previous_session_retained_and_not_replayed(self):

        self.active.write_text("[2026-01-03 14:32:10] [ERROR] histórico\n")
        self.active.chmod(0o600)
        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.start_service_log()
        self.logs.write_log("Inicio")
        self.assertIn("histórico", self.active.with_suffix(".log.1").read_text())
        self.assertNotIn("histórico", self.active.read_text())
        sink.offer.assert_not_called()

    def test_disabled_logging_can_attach_the_current_error_from_memory(self):

        self.utils.addon.getSettingBool.return_value = False
        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.write_log("Transacción fallida", "ERROR", module="RECOVERY")
        snapshot = Path(self.logs.create_log_snapshot(alert_records=(sink.offer.call_args.args[0],)))
        self.addCleanup(snapshot.unlink)
        self.assertIn("[ERROR  ] [RECOVERY] Transacción fallida", snapshot.read_text())
        self.assertFalse(self.active.exists())
        self.assertIsNone(self.logs.create_log_snapshot())

    def test_alert_preserves_exact_current_log_after_rotation(self):
        self.logs.start_service_log()

        self.logs.MAX_LOG_BYTES = 192
        sink = Mock()
        self.logs.set_alert_sink(sink)
        self.logs.write_log("Fallo anterior al cambio de archivo.", "ERROR", module="REPORT")
        event = sink.offer.call_args.args[0]
        for _ in range(10):
            self.logs.write_log("Registro de la siguiente fase de mantenimiento.", module="LIBRARY")
        self.assertLessEqual(self.active.stat().st_size, self.logs.MAX_LOG_BYTES)
        snapshot = Path(self.logs.create_log_snapshot(alert_records=(event,)))
        self.addCleanup(snapshot.unlink)
        self.assertEqual(snapshot.read_bytes(), self.active.read_bytes())

    def test_unchanged_polls_are_debug_until_next_transition(self):

        for _ in range(60):
            self.logs.state("scan", "Escaneo aplazado: Kodi ocupado.", module="LIBRARY")
        self.logs.clear_state("scan")
        self.logs.state("scan", "Escaneo aplazado: Kodi ocupado.", module="LIBRARY")
        self.assertEqual(len(self.active.read_text().splitlines()), 2)
        self.assertEqual(self.xbmc.log.call_count, 61)


    def test_report_retries_only_alert_after_exhaustion(self):

        import subprocess

        from lib import rclone_two_mount_writer_fence as fence
        from lib import rclone_two_mount_boot_guard as guard

        # Use the actual cooperative lock in an isolated directory.
        # The test simulates healthy storage, not real device state.
        for patcher in (
            patch.object(fence.quiesce, "operation", side_effect=nullcontext),
            patch.object(
                fence, "FENCE_PARENT",
                str(self.root / "writer-fence")
            ),
            patch.object(
                fence, "normalization_pending",
                return_value=False
            ),
            patch.object(
                guard, "recovery_required",
                return_value=False
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        spec = importlib.util.spec_from_file_location("rclone_log_tests", ROOT / "lib/rclone_utils.py")
        rclone = importlib.util.module_from_spec(spec)
        with patch.object(lib, "log_utils", self.logs, create=True):
            spec.loader.exec_module(rclone)
        sink = Mock()
        self.logs.set_alert_sink(sink)
        source = self.root / "source.log"
        source.write_text("test")
        rclone.RCLONE_BACKOFF_BASE = 0
        rclone.RCLONE_RETRIES = 3
        failed = subprocess.CompletedProcess([], 1, b"", b"https://example.invalid/?access_token=secret")
        passed = subprocess.CompletedProcess([], 0, b"", b"")

        with patch.object(rclone, "_select_tmp_dir", return_value=str(self.root / "temp")), \
             patch.object(rclone, "which_rclone", return_value="rclone"), \
             patch.object(rclone, "_copy_atomic", return_value=True), \
             patch.object(rclone, "_stat_remote", return_value={"exists":True,"size":4}):
            with patch.object(rclone.subprocess, "run", side_effect=[failed, passed]):
                self.assertTrue(rclone.copy_to_tmp_then_move_remote(str(source), "log", "test/output.log"))
            sink.offer.assert_not_called()
            with patch.object(rclone.subprocess, "run", side_effect=[failed, failed, failed]):
                self.assertFalse(rclone.copy_to_tmp_then_move_remote(str(source), "log", "test/output.log"))
            sink.offer.assert_called_once()
            event, incident = sink.offer.call_args.args
            self.assertEqual((event.module, incident), ("REPORT", "subida"))
            self.assertIn("fallida tras 3 intentos", event.message)
        self.assertNotIn("access_token", self.active.read_text())


if __name__ == "__main__":
    unittest.main()
