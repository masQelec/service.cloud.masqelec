import ast
import unittest
from pathlib import Path
from unittest.mock import Mock

from lib import log_records

SOURCE = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/service.py"


class R33Logging(unittest.TestCase):
    def test_technical_values_and_privacy(self):
        message = ("Arranque temprano (2026-12-09 08:51:09) · versión 21.3.27.1 · 409429 bytes · "
                   "https://private.example/config?token=donotshow · 192.168.10.70 · "
                   "fe80::aabb:ccdd:ef00 · Authorization: Bearer confidential")
        result = log_records.sanitize(message)
        for value in ("2026-12-09 08:51:09", "21.3.27.1", "409429 bytes"):
            self.assertIn(value, result)
        for value in ("private.example", "donotshow", "192.168.10.70", "fe80", "confidential"):
            self.assertNotIn(value, result)

    def test_pvr_summary_maintains_cooldown_without_second_error(self):
        task = next(node for node in ast.parse(SOURCE.read_text()).body
                    if isinstance(node, ast.FunctionDef) and node.name == "_task_mark_failure")
        functions = ast.Module(body=[task], type_ignores=[])
        logger = Mock()
        context = {"log_utils": logger, "log": Mock(), "time": Mock(),
                   "_TASK_FAILS": {}, "_TASK_MODULE": {"pvr": "PVR"},
                   "_TASK_COOLDOWN_UNTIL": {}, "_TASK_FAIL_THRESHOLD": 3, "_TASK_COOLDOWN_SECS": 3600}
        context["time"].time.return_value = 100
        exec(compile(functions, str(SOURCE), "exec"), context)
        for _ in range(3):
            context["_task_mark_failure"]("pvr", "Mantenimiento PVR", "tvheadend_config", log_error=False)
        self.assertEqual(context["_TASK_COOLDOWN_UNTIL"]["pvr"], 3700)
        self.assertTrue(all(call.args[1] == "DEBUG" for call in logger.write_log.call_args_list))


if __name__ == "__main__":
    unittest.main()
