import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

import lib
from lib import log_records

ADDON = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class ErrorAlertTests(unittest.TestCase):
    def setUp(self):
        mocked = {}
        for name in ("log_utils", "device_utils", "crypto_utils", "constants"):
            module = types.ModuleType("lib." + name)
            mocked[module.__name__] = module
            binding = patch.object(lib, name, module, create=True)
            binding.start()
            self.addCleanup(binding.stop)
        constants = mocked["lib.constants"]
        constants.TG_TOKEN_B64 = constants.TG_CHATID = ""
        patcher = patch.dict(sys.modules, mocked)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location("telegram_alert_tests", ADDON / "lib/telegram_utils.py")
        self.telegram = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.telegram)
        self.telegram._GROUP_SECONDS = .01
        self.telegram._RETRY_DELAYS = (.025, .04)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.telegram.log_utils.PROFILE_PATH = temp.name
        self.telegram.log_utils.write_log = Mock()
        self.telegram.log_utils.exception = Mock()
        identity = log_records.ReportIdentity("RedLab", "066230512670", "eth0")
        self.telegram.log_utils.report_identity = lambda: identity
        self.telegram.log_utils.report_filename = identity.filename
        self.telegram.log_utils.create_log_snapshot = self.snapshot
        self.telegram._tg_get_plain_credentials = lambda: ("fake-token", "lab")
        self.alerts = self.sender()
        self.http = patch.object(self.telegram.urllib.request, "urlopen")
        self.urlopen = self.http.start()
        self.addCleanup(self.http.stop)

    def sender(self):
        alerts = self.telegram.ErrorAlerts("Equipo lab · MASTER · NG · Cloud 2.3.28")
        self.addCleanup(self.shutdown, alerts)
        return alerts

    def shutdown(self, alerts):
        alerts.close()
        if alerts._thread.ident is not None:
            alerts._thread.join(2)
            self.assertFalse(alerts._thread.is_alive())

    def error(self, text="Falló el proceso.", module="PVR"):
        return log_records.record(text, "ERROR", module)

    def snapshot(self, *, alert_records):
        snapshot = self.folder / "attachment.log"
        snapshot.write_text("\n".join(event.line() for event in alert_records))
        return str(snapshot)

    def response(self, status=200, *, ok=True, document=False):
        result = {"message_id": 42}
        if document:
            result["document"] = {"file_id": "lab"}
        reply = io.BytesIO(json.dumps({"ok": ok, "result": result}).encode())
        reply.status = status
        return reply

    def wait(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertTrue(predicate())

    def confirmed(self):
        path = self.folder / "telegram-alerts.json"
        return json.loads(path.read_text())["confirmed"] if path.exists() else []

    def successful_api(self, request, **kwargs):
        return self.response(document=request.full_url.endswith("/sendDocument"))

    def methods(self):
        return [call.args[0].full_url.rsplit("/", 1)[-1] for call in self.urlopen.call_args_list]

    def test_header_and_attachment_use_private_report_identity(self):
        from urllib.parse import parse_qs

        self.urlopen.side_effect = self.successful_api
        self.alerts.start()
        self.alerts.offer(self.error())
        self.wait(lambda: self.methods() == ["sendMessage", "sendDocument"])
        message, document = [call.args[0].data for call in self.urlopen.call_args_list]
        text = parse_qs(message.decode())["text"][0]
        self.assertIn("Cloud masQelec · ERROR\nDispositivo: RedLab\nMAC Ethernet: 06:62:30:51:26:70", text)
        self.assertIn(b'filename="RedLab_066230512670_service.log"', document)

    def test_info_warning_and_telegram_errors_do_not_alert(self):
        self.alerts.start()
        for level in ("INFO", "WARNING"):
            self.alerts.offer(log_records.record("[ERROR] citado", level, "REPORT"))
        self.alerts.offer(self.error(module="TELEGRAM"))
        self.shutdown(self.alerts)
        self.urlopen.assert_not_called()
        self.assertFalse((self.folder / "telegram-alerts.json").exists())

    def test_initial_offline_then_success(self):
        self.urlopen.side_effect = [urllib.error.URLError("offline"), self.response(),
                                    self.response(document=True)]
        self.alerts.start()
        self.alerts.offer(self.error())
        self.wait(self.confirmed)
        self.assertEqual(self.methods(), ["sendMessage", "sendMessage", "sendDocument"])
        self.assertFalse((self.folder / "attachment.log").exists())

    def test_document_only_retried_and_http_200_with_ok_false_is_failure(self):
        self.urlopen.side_effect = [self.response(), self.response(ok=False, document=True),
                                    self.response(document=True)]
        self.alerts.start()
        self.alerts.offer(self.error())
        self.wait(self.confirmed)
        self.assertEqual(self.methods(), ["sendMessage", "sendDocument", "sendDocument"])

    def test_permanent_failure_releases_cause_without_recursion(self):
        attempts = []

        def permanently_unavailable(*args, **kwargs):
            attempts.append(time.monotonic())
            return self.response(403, ok=False)

        self.urlopen.side_effect = permanently_unavailable
        self.alerts.start()
        self.alerts.offer(self.error())
        self.wait(lambda: self.telegram.log_utils.write_log.call_count == 1)
        self.assertEqual(self.methods(), ["sendMessage"] * 3)
        for previous, following, delay in zip(attempts, attempts[1:], self.telegram._RETRY_DELAYS):
            self.assertGreaterEqual(following - previous, delay)
        self.assertEqual(self.confirmed(), [])
        warning = self.telegram.log_utils.write_log.call_args
        self.assertEqual(warning.args[1], "WARNING")
        self.assertEqual(warning.kwargs["module"], "TELEGRAM")
        self.urlopen.side_effect = self.successful_api
        self.alerts.offer(self.error())
        self.wait(self.confirmed)
        self.assertEqual(self.methods(), ["sendMessage"] * 4 + ["sendDocument"])

    def test_dedup_pending_confirmed_and_independent_modules(self):
        self.urlopen.side_effect = self.successful_api
        event = self.error()
        self.alerts.offer(event, "tarea")
        self.alerts.offer(event, "tarea")
        self.alerts.start()
        self.wait(self.confirmed)
        self.alerts.offer(event, "tarea")
        self.alerts.offer(self.error(module="RCLONE"), "tarea")
        self.wait(lambda: len(self.confirmed()) == 2)
        self.assertEqual(self.methods(), ["sendMessage", "sendDocument"] * 2)

    def test_resolved_cause_can_reappear(self):
        self.urlopen.side_effect = self.successful_api
        self.alerts.start()
        self.alerts.offer(self.error(), "tarea")
        self.wait(self.confirmed)
        self.alerts.resolve("PVR", "tarea")
        self.alerts.offer(self.error(), "tarea")
        self.wait(lambda: len(self.methods()) == 4)
        self.shutdown(self.alerts)
        self.assertEqual(len(self.confirmed()), 1)

    def test_restart_pending_resumes_only_document_and_confirmed_not_replayed(self):
        self.telegram._RETRY_DELAYS = (.4, .45)
        self.urlopen.side_effect = [self.response(), self.response(ok=False, document=True),
                                    self.response(document=True)]
        self.alerts.start()
        event = self.error("Falló la petición a https://private.test/?token=privado")
        self.alerts.offer(event, "tarea")
        self.wait(lambda: len(self.methods()) == 2)
        self.shutdown(self.alerts)
        state = self.folder / "telegram-alerts.json"
        saved = json.loads(state.read_text())
        self.assertTrue(saved["active"]["message_sent"])
        self.assertEqual(saved["active"]["failures"], 1)
        self.assertNotIn("private.test", state.read_text())
        self.assertNotIn("privado", state.read_text())
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        (self.folder / "service.log").write_text(self.error("Error histórico ajeno").line())
        restarted = self.sender()
        restarted.offer(event, "tarea")
        restarted.start()
        self.wait(self.confirmed)
        self.shutdown(restarted)
        self.assertEqual(self.methods(), ["sendMessage", "sendDocument", "sendDocument"])
        again = self.sender()
        again.offer(event, "tarea")
        again.start()
        self.wait(lambda: bool(again._confirmed))
        self.shutdown(again)
        self.assertEqual(self.methods(), ["sendMessage", "sendDocument", "sendDocument"])

    def test_recovery_before_restore_rearms_saved_cause(self):
        self.urlopen.side_effect = self.successful_api
        self.alerts.start()
        self.alerts.offer(self.error(), "tarea")
        self.wait(self.confirmed)
        self.shutdown(self.alerts)
        restarted = self.sender()
        restarted.resolve("PVR", "tarea")
        restarted.offer(self.error(), "tarea")
        restarted.start()
        self.wait(lambda: len(self.methods()) == 4)
        self.shutdown(restarted)
        self.assertEqual(self.methods(), ["sendMessage", "sendDocument"] * 2)

    def test_queue_saturation_counts_inflight_and_does_not_block_producers(self):
        entered = threading.Event()
        release = threading.Event()

        def api(request, **kwargs):
            if request.full_url.endswith("/sendDocument"):
                self.assertIn(b"[ERROR  ] [PVR     ]", request.data)
                entered.set()
                if not release.wait(2):
                    raise TimeoutError
            return self.successful_api(request, **kwargs)

        self.urlopen.side_effect = api
        self.alerts.start()
        self.alerts.offer(self.error())
        try:
            self.assertTrue(entered.wait(2))
            start = time.monotonic()
            for n in range(80):
                self.alerts.offer(self.error(text=f"Fallo {n}."))
            self.assertLess(time.monotonic() - start, .3)
            self.assertEqual(len(self.alerts._waiting), self.telegram._MAX_PENDING - 1)
            self.assertEqual(self.alerts.dropped, 81 - self.telegram._MAX_PENDING)
        finally:
            release.set()
        self.shutdown(self.alerts)
        self.assertFalse((self.folder / "attachment.log").exists())
        self.assertTrue(any("Cola llena" in call.args[0]
                            for call in self.telegram.log_utils.write_log.call_args_list))

    def test_transport_rejects_malformed_or_wrong_response(self):
        invalid = io.BytesIO(b"not-json")
        invalid.status = 200
        self.urlopen.side_effect = [invalid, self.response(), self.response(ok=False)]
        self.assertFalse(self.telegram.telegram_send_message_encrypted("texto"))
        snapshot = self.snapshot(alert_records=[self.error()])
        self.assertFalse(self.telegram.telegram_send_document_encrypted(snapshot, "service.log"))
        self.assertFalse(self.telegram.telegram_send_message_encrypted("texto"))

    def test_backward_parser_severity_slot_is_not_message_text(self):
        for line in ("[2026-10-10 03:00:00] [INFO] Cita [ERROR]",
                     "[2026-10-10 03:00:00] [WARNING] [PVR] Valor degradado"):
            self.assertNotEqual(log_records.parse(line).level, "ERROR")
        self.assertEqual(log_records.parse("[2026-10-10 03:00:00] [ERROR] [PVR] Falló.").module, "PVR")
        self.assertIsNone(log_records.parse("detalle sin cabecera [ERROR]"))


if __name__ == "__main__":
    unittest.main()
