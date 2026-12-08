"""Interactive firmware tests using the existing signed laboratory fixture."""
import unittest
from unittest.mock import Mock

from lib import firmware_activity as activity
from lib import firmware_install as install
from lib import firmware_transaction as tx
from lib import firmware_resume as resume

import test_firmware_resume as fixtures


class InteractiveFirmwareTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.FirmwareResumeTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.lab = self.fixture.lab
        self.installer = self.lab.installer
        self.ui = Mock()
        self.ui.offer_reboot.return_value = False
        self.installer.ui = self.ui
        self.installer.explicit_activity_check = Mock(return_value=activity.decision(activity.IDLE))

    def test_stage_while_playing_and_resume_without_reboot(self):
        self.lab.activity_status = activity.tvh.DEFERRED_KODI_PLAYBACK
        result = self.lab.run_install()
        self.assertEqual(result.status, install.USER_REBOOT_DEFERRED)
        self.assertTrue(self.lab.destination.exists())
        self.assertEqual(self.lab.journal.read()["phase"], tx.STAGED)
        self.assertEqual(self.fixture.run_resume().status, resume.WAITING_REBOOT)
        self.assertNotIn("reboot", self.lab.calls)
        self.ui.offer_reboot.assert_called_once()

    def test_explicit_reboot_ignores_idle_only(self):
        self.lab.activity_status = activity.DEFERRED_USER_ACTIVITY
        self.ui.offer_reboot.return_value = True
        self.assertEqual(self.lab.run_install().status, install.REBOOT_REQUEST_ACCEPTED)
        self.assertEqual(self.lab.calls.count("reboot"), 1)

    def test_explicit_reboot_recording_blocked(self):
        self.ui.offer_reboot.return_value = True
        self.installer.explicit_activity_check.return_value = activity.decision(activity.tvh.DEFERRED_RECORDING)
        self.assertEqual(self.lab.run_install().status, activity.tvh.DEFERRED_RECORDING)
        self.assertTrue(self.lab.destination.exists())
        self.assertNotIn("reboot", self.lab.calls)

    def test_rejected_reboot_keeps_package(self):
        self.ui.offer_reboot.return_value = True
        self.lab.reboot_outcome = install.REJECTED
        self.assertEqual(self.lab.run_install().status, install.USER_REBOOT_DEFERRED)
        self.assertEqual(self.lab.journal.read()["phase"], tx.STAGED)
        self.assertTrue(self.lab.destination.exists())
        self.assertEqual(self.fixture.run_resume().status, resume.WAITING_REBOOT)
        self.assertEqual(self.lab.calls.count("reboot"), 1)

    def test_unknown_reboot_never_repeated(self):
        self.ui.offer_reboot.return_value = True
        self.lab.reboot_outcome = install.UNKNOWN
        self.assertEqual(self.lab.run_install().status, install.REBOOT_REQUEST_UNKNOWN)
        self.assertEqual(self.fixture.run_resume().status, resume.WAITING_REBOOT)
        self.assertEqual(self.lab.calls.count("reboot"), 1)
