import unittest
from lib import status_messages as m, log_records

class HumanStatusTests(unittest.TestCase):
    def test_runtime_translations(self):
        for code in ("DEFERRED_MAINTENANCE", "DEFERRED_MEDIA_TOPOLOGY", "GAMING_VIEW_RO",
                     "RECOVERED_MEDIA_BINDS", "BLOCKED_MEDIA_BIND_REPAIR", "DEFERRED_MEDIA_BIND_SOURCE"):
            message = log_records.record("Mantenimiento ["+code+"]", "INFO", "RCLONE").message
            self.assertNotIn(code, message)
            self.assertIn(m.describe(code), message)
            self.assertEqual(m.humanize_message(message), message)

    def test_unmapped_state_is_humanized(self):
        self.assertNotIn("DEFERRED_FUTURE_FIXTURE", m.describe("DEFERRED_FUTURE_FIXTURE"))
        self.assertNotIn("BLOCKED_FUTURE_FIXTURE",
                         log_records.record("Resultado: BLOCKED_FUTURE_FIXTURE", "WARNING").message)

    def test_debug_keeps_code_and_sanitizes(self):
        msg = log_records.record("DEFERRED_MEDIA_TOPOLOGY token=fixture_secret", "DEBUG").message
        self.assertIn("DEFERRED_MEDIA_TOPOLOGY", msg)
        self.assertNotIn("fixture_secret", msg)

    def test_preserves_normal_text(self):
        text = "IPTV, API, FUSE, XMLTV y NG. Tvheadend 21.3.27."
        self.assertEqual(m.humanize_message(text), text)
        self.assertEqual(log_records.record(text, "INFO", "PVR").message, text)
