"""Interactive firmware tests using the existing signed laboratory fixture."""
import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule
from unittest.mock import Mock

from lib import firmware_activity as activity
from lib import firmware_install as install
from lib import firmware_ui as prompt
from lib import firmware_version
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
        self.ui.offer_reboot.return_value = prompt.REBOOT_LATER
        self.installer.ui = self.ui
        self.installer.explicit_activity_check = Mock(return_value=activity.decision(activity.IDLE))

    def answer(self, result, response):
        self.assertEqual(result.status, install.OFFER_REBOOT)
        return self.installer.request_prompt_reboot(
            result.prompt, (firmware_version.FirmwareIdentity("21.2.5"), "2.3.11"),
            lambda: False, response,
        )

    def run_install(self):
        return self.answer(self.lab.run_install(), prompt.REBOOT_NOW)

    def test_stage_while_playing_waits_for_idle_before_prompt(self):
        self.lab.activity_status = activity.tvh.DEFERRED_KODI_PLAYBACK
        result = self.lab.run_install()
        self.assertEqual(result.status, activity.tvh.DEFERRED_KODI_PLAYBACK)
        self.assertTrue(self.lab.destination.exists())
        data = self.lab.journal.read()
        self.assertEqual(data["phase"], tx.STAGED)
        self.assertEqual(self.fixture.run_resume().reason, install.AUTO_REBOOT_WAITING)
        self.assertNotIn("reboot", self.lab.calls)
        self.ui.offer_reboot.assert_not_called()
        self.lab.activity_status = activity.IDLE
        self.assertEqual(self.installer.offer_prepared(data, self.lab.journal.publication(data)).status,
                         install.OFFER_REBOOT)
        self.assertEqual(self.fixture.run_resume().reason, install.USER_REBOOT_DEFERRED)

    def test_timeout_checks_actual_inactivity(self):
        result = self.lab.run_install()
        self.lab.activity_status = activity.DEFERRED_USER_ACTIVITY
        self.assertEqual(self.answer(result, prompt.TIMED_OUT).status, activity.DEFERRED_USER_ACTIVITY)
        self.assertTrue(self.lab.destination.exists())
        self.assertNotIn("reboot", self.lab.calls)

    def test_timeout_reboots_once_when_idle(self):
        result = self.lab.run_install()
        self.assertEqual(self.answer(result, prompt.TIMED_OUT).status, install.REBOOT_REQUEST_ACCEPTED)
        self.assertEqual(self.answer(result, prompt.TIMED_OUT).status, "DEFERRED_REBOOT_CONTEXT_CHANGED")
        self.assertEqual(self.lab.calls.count("reboot"), 1)

    def test_timeout_rechecks_safety(self):
        result = self.lab.run_install()
        for blocked in (activity.tvh.DEFERRED_RECORDING, activity.tvh.DEFERRED_UPCOMING_RECORDING,
                        activity.tvh.DEFERRED_KODI_PLAYBACK, activity.DEFERRED_LIBRARY_ACTIVITY,
                        activity.DEFERRED_ACTIVITY_UNKNOWN):
            with self.subTest(blocked=blocked):
                self.lab.activity_status = blocked
                self.assertEqual(self.answer(result, prompt.TIMED_OUT).status, blocked)
        self.assertNotIn("reboot", self.lab.calls)

    def test_explicit_reboot_ignores_idle_only(self):
        result = self.lab.run_install()
        self.lab.activity_status = activity.DEFERRED_USER_ACTIVITY
        self.assertEqual(self.answer(result, prompt.REBOOT_NOW).status, install.REBOOT_REQUEST_ACCEPTED)
        self.assertEqual(self.lab.calls.count("reboot"), 1)

    def test_explicit_reboot_recording_blocked(self):
        self.installer.explicit_activity_check.return_value = activity.decision(activity.tvh.DEFERRED_RECORDING)
        self.assertEqual(self.run_install().status, activity.tvh.DEFERRED_RECORDING)
        self.assertTrue(self.lab.destination.exists())
        self.assertNotIn("reboot", self.lab.calls)

    def test_rejected_reboot_keeps_package(self):
        self.lab.reboot_outcome = install.REJECTED
        self.assertEqual(self.run_install().status, install.USER_REBOOT_DEFERRED)
        self.assertEqual(self.lab.journal.read()["phase"], tx.STAGED)
        self.assertTrue(self.lab.destination.exists())
        self.assertEqual(self.fixture.run_resume().status, resume.WAITING_REBOOT)
        self.assertEqual(self.lab.calls.count("reboot"), 1)

    def test_unknown_reboot_never_repeated(self):
        self.lab.reboot_outcome = install.UNKNOWN
        self.assertEqual(self.run_install().status, install.REBOOT_REQUEST_UNKNOWN)
        self.assertEqual(self.fixture.run_resume().status, resume.WAITING_REBOOT)
        self.assertEqual(self.lab.calls.count("reboot"), 1)
