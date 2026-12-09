import importlib.util
import sys
import tempfile
import threading
import time
import types
import unittest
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
        self.alerts = self.telegram.ErrorAlerts("Equipo lab · MASTER · NG · Cloud 2.3.28")
        self.telegram.log_utils.write_log = Mock()
        self.telegram.log_utils.exception = Mock()

    def error(self, text="Falló el proceso.", module="PVR"):
        return log_records.record(text, "ERROR", module)

    def test_only_structural_errors_and_bounded_queue(self):
        for level in ("INFO", "WARNING"):
            self.alerts.offer(log_records.record("[ERROR] citado", level, "REPORT"))
        self.alerts.offer(self.error(module="TELEGRAM"))
        self.assertTrue(self.alerts._queue.empty())
        for n in range(80):
            self.alerts.offer(self.error(text=f"Fallo {n}."))
        self.assertEqual(self.alerts._queue.qsize(), self.telegram._MAX_PENDING)
        self.assertEqual(self.alerts.dropped, 80 - self.telegram._MAX_PENDING)

    def test_dedup_independent_causes_and_recovery(self):
        first = self.error()
        self.alerts.offer(first, "tarea")
        self.alerts.offer(first, "tarea")
        self.alerts.offer(self.error("Otro error.", "PVR"), "tarea")
        self.alerts.offer(self.error(module="RCLONE"), "tarea")
        self.assertEqual(self.alerts._queue.qsize(), 3)
        self.alerts.resolve("PVR", "tarea")
        self.alerts.offer(first, "tarea")
        self.assertEqual(self.alerts._queue.qsize(), 4)

    def test_snapshot_contains_error_and_network_does_not_hold_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / "attachment.log"
            called = threading.Event()
            release = threading.Event()

            def make_snapshot(*, alert_records):
                snapshot.write_text("\n".join(event.line() for event in alert_records))
                return str(snapshot)

            def document(path, name, **kwargs):
                self.assertEqual(name, "service.log")
                self.assertIn("[ERROR] [PVR]", Path(path).read_text())
                called.set()
                release.wait(timeout=2)
                return False

            self.telegram.log_utils.create_log_snapshot = make_snapshot
            self.telegram.telegram_send_message_encrypted = Mock(return_value=True)
            self.telegram.telegram_send_document_encrypted = document
            self.alerts.start()
            try:
                self.alerts.offer(self.error())
                self.assertTrue(called.wait(2))
                start = time.monotonic()
                self.alerts.offer(self.error(text="Fallo posterior.", module="PVR"))
                self.assertLess(time.monotonic() - start, .3)
            finally:
                release.set()
                self.alerts.close()
                self.alerts._thread.join(2)
            self.assertFalse(snapshot.exists())
            self.assertFalse(self.alerts._thread.is_alive())
            self.assertTrue(self.telegram.log_utils.write_log.called)
            self.assertTrue(all(call.args[1] == "WARNING" and call.kwargs["module"] == "TELEGRAM"
                                for call in self.telegram.log_utils.write_log.call_args_list))

    def test_backward_parser_severity_slot_is_not_message_text(self):
        for line in ("[2026-10-10 03:00:00] [INFO] Cita [ERROR]",
                     "[2026-10-10 03:00:00] [WARNING] [PVR] Valor degradado"):
            self.assertNotEqual(log_records.parse(line).level, "ERROR")
        self.assertEqual(log_records.parse("[2026-10-10 03:00:00] [ERROR] [PVR] Falló.").module, "PVR")
        self.assertIsNone(log_records.parse("detalle sin cabecera [ERROR]"))


if __name__ == "__main__":
    unittest.main()
