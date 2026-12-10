import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service.cloud.masqelec"))
from lib import firmware_ui as prompt
from lib.firmware_ui import FirmwareUI
from lib.firmware_transport import report_package_progress


class FirmwareUITest(unittest.TestCase):
    def setUp(self):
        self.gui = Mock()
        self.clock = Mock(return_value=0)
        self.ui = FirmwareUI(self.gui, clock=self.clock)
        self.release = Mock(version="21.3.1")
        self.release.package.size_bytes = 104857600

    def test_automatic_download_notifies_without_modal(self):
        self.ui.begin_download(self.release)
        self.gui.Dialog.return_value.notification.assert_called_once_with(
            "KodiELEC", "Nueva actualización disponible. Iniciando descarga automática", time=5000,
        )
        self.gui.Dialog.return_value.yesno.assert_not_called()
        self.gui.DialogProgressBG.return_value.create.assert_called_once()

    def test_dialog_response_codes_remain_distinct(self):
        for result in (*prompt.PROMPT_RESULTS, "invalid"):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as directory:
                self.ui.monitor = Mock()
                self.ui.monitor.abortRequested.return_value = False
                self.ui.prompt_directory = directory

                def respond(command):
                    request = Path(re.fullmatch(r'RunScript\("[^"]+","([^"]+)"\)', command)[1])
                    self.assertEqual(request.read_text(), self.release.version)
                    request.with_name("response").write_text(result)

                self.ui.kodi = Mock()
                self.ui.kodi.executebuiltin.side_effect = respond
                expected = result if result in prompt.PROMPT_RESULTS else prompt.REBOOT_CANCELLED
                self.assertEqual(self.ui.offer_reboot(self.release), expected)
                self.assertEqual(list(Path(directory).iterdir()), [])

    def test_abort_while_dialog_open_invalidates_request(self):
        with tempfile.TemporaryDirectory() as directory:
            self.ui.monitor = Mock()
            self.ui.monitor.abortRequested.return_value = False
            self.ui.monitor.abortRequested.side_effect = (False, False, True, True)
            self.ui.wait = Mock()
            self.ui.prompt_directory = directory
            self.ui.kodi = Mock()
            self.assertEqual(self.ui.offer_reboot(self.release), prompt.CLOUD_STOPPED)
            self.ui.kodi.executebuiltin.assert_called_once()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_progress_throttled_and_never_100_before_verification(self):
        self.ui.begin_download(self.release)
        bar = self.gui.DialogProgressBG.return_value
        self.ui.update_download(50, 100)
        self.ui.update_download(90, 100)
        self.assertEqual(bar.update.call_count, 1)
        self.clock.return_value = 2
        self.ui.update_download(100, 100)
        self.assertEqual(bar.update.call_args.args[0], 99)
        self.ui.close_download()
        bar.close.assert_called_once()

    def test_progress_observer_cannot_abort_transfer(self):
        callback = Mock(side_effect=RuntimeError("GUI"))
        report_package_progress(callback, 20, 100)
        callback.assert_called_once_with(20, 100)
        report_package_progress(callback, 101, 100)
        self.assertEqual(callback.call_count, 1)

    def test_close_clears_state_even_on_gui_error(self):
        self.ui.begin_download(self.release)
        self.gui.DialogProgressBG.return_value.close.side_effect = RuntimeError()
        self.ui.close_download()
        self.assertIsNone(self.ui.progress)
