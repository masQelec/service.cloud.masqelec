# -*- coding: utf-8 -*-

import json
import threading
import time
import unittest

from unittest.mock import patch

from lib import firmware_activity as activity
from lib import firmware_policy as policy
from lib import tvheadend_activity as tvh


class FirmwareActivityTests(unittest.TestCase):

    def setUp(self):

        self.now = 1800000000

        self.players = []
        self.conditions = {}
        self.idle = 300
        self.abort = False

        self.snapshot = {
            "current_time": self.now,
            "subscription_count": 0,
            "connection_count": 1,
            "activities": {
                "dvr": 0,
                "ota_grabber": 0,
                "int_grabber": 0,
                "mux_scheduler": 0,
            },
        }

        self.api_calls = []

    def rpc(self, raw):

        request = json.loads(raw)

        self.assertEqual(
            request["method"],
            "Player.GetActivePlayers",
        )

        return json.dumps({
            "jsonrpc": "2.0",
            "id": request["id"],
            "result": self.players,
        })

    def visible(self, name):

        return self.conditions.get(
            name, False
        )

    def idle_seconds(self):

        return self.idle

    def abort_requested(self):

        return self.abort

    def api(self, endpoint, **kwargs):

        self.api_calls.append(endpoint)

        self.assertEqual(
            endpoint, "status/activity"
        )

        return (
            True,
            200,
            self.snapshot,
            "",
        )

    def check(self, api=None):

        return activity.check_activity(
            self.rpc,
            self.visible,
            self.idle_seconds,
            self.api if api is None else api,
            self.abort_requested,
        )

    def test_idle_allowed(self):

        self.assertTrue(
            self.check().allowed
        )

    def test_idle_boundary(self):

        self.idle = (
            policy.USER_IDLE_SECONDS - 1
        )

        self.assertEqual(
            self.check().status,
            activity.DEFERRED_USER_ACTIVITY,
        )

        self.idle += 1

        self.assertTrue(
            self.check().allowed
        )

    def test_active_player(self):

        self.players = [
            {"playerid": 1, "type": "video"}
        ]

        self.assertEqual(
            self.check().status,
            tvh.DEFERRED_KODI_PLAYBACK,
        )

        self.assertEqual(
            self.api_calls, []
        )

    def test_playback_conditions(self):

        for name in (
            activity.PLAYBACK_CONDITIONS
        ):

            with self.subTest(name=name):

                self.conditions = {
                    name: True,
                }

                self.assertEqual(
                    self.check().status,
                    tvh.DEFERRED_KODI_PLAYBACK,
                )

    def test_library_conditions(self):

        for name in (
            activity.LIBRARY_CONDITIONS
        ):

            with self.subTest(name=name):

                self.conditions = {
                    name: True,
                }

                self.assertEqual(
                    self.check().status,
                    activity.DEFERRED_LIBRARY_ACTIVITY,
                )

    def test_recording_conditions(self):

        for name in (
            activity.RECORDING_CONDITIONS
        ):

            with self.subTest(name=name):

                self.conditions = {
                    name: True,
                }

                self.assertEqual(
                    self.check().status,
                    tvh.DEFERRED_RECORDING,
                )

    def test_modal_dialog(self):

        self.conditions[
            "System.HasModalDialog"
        ] = True

        self.assertEqual(
            self.check().status,
            activity.DEFERRED_KODI_DIALOG,
        )

    def test_invalid_idle_values(self):

        for value in (
            None, True, -1, "300", 300.0
        ):

            with self.subTest(value=value):

                self.idle = value

                self.assertEqual(
                    self.check().status,
                    activity.DEFERRED_ACTIVITY_UNKNOWN,
                )

    def test_condition_exception(self):

        with patch.object(
            self,
            "visible",
            side_effect=RuntimeError("test"),
        ):

            self.assertFalse(
                self.check().allowed
            )

    def test_invalid_condition_value(self):

        self.conditions[
            "Player.Paused"
        ] = None

        self.assertFalse(
            self.check().allowed
        )

    def test_idle_exception(self):

        with patch.object(
            self,
            "idle_seconds",
            side_effect=RuntimeError("test"),
        ):

            self.assertFalse(
                self.check().allowed
            )

    def test_abort_requested(self):

        self.abort = True

        self.assertEqual(
            self.check().status,
            activity.DEFERRED_ABORT,
        )

        self.assertEqual(
            self.api_calls, []
        )

    def test_abort_invalid(self):

        self.abort = None

        self.assertFalse(
            self.check().allowed
        )

    def test_tvh_active_recording(self):

        self.snapshot["activities"]["dvr"] = (
            self.now - 10
        )

        self.assertEqual(
            self.check().status,
            tvh.DEFERRED_RECORDING,
        )

    def test_tvh_upcoming_recording_boundary(self):

        self.snapshot["activities"]["dvr"] = (
            self.now + 1800
        )

        self.assertEqual(
            self.check().status,
            tvh.DEFERRED_UPCOMING_RECORDING,
        )

        self.snapshot["activities"]["dvr"] += 1

        self.assertTrue(
            self.check().allowed
        )

    def test_original_tvh_guard_preserved(self):

        self.snapshot["activities"]["dvr"] = (
            self.now + 1200
        )

        self.assertTrue(
            tvh.evaluate_tvh_activity(
                self.snapshot
            ).allowed
        )

        self.assertFalse(
            self.check().allowed
        )

        self.assertEqual(
            tvh.DVR_GUARD_SECONDS,
            900,
        )

    def test_invalid_guard_values(self):

        for value in (
            None, True, 0, -1, 899,
            86401, 1800.0, "1800"
        ):

            with self.subTest(value=value):

                result = (
                    tvh.evaluate_tvh_activity(
                        self.snapshot,
                        dvr_guard_seconds=value,
                    )
                )

                self.assertFalse(
                    result.allowed
                )

    def test_tvh_subscriptions(self):

        self.snapshot[
            "subscription_count"
        ] = 1

        self.assertEqual(
            self.check().status,
            tvh.DEFERRED_TVH_SUBSCRIPTIONS,
        )

    def test_tvh_background_activity(self):

        self.snapshot["activities"][
            "int_grabber"
        ] = self.now

        self.assertEqual(
            self.check().status,
            tvh.DEFERRED_BACKGROUND_ACTIVITY,
        )

    def test_tvh_invalid_snapshot(self):

        del self.snapshot["activities"]["dvr"]

        self.assertFalse(
            self.check().allowed
        )

    def test_tvh_unavailable(self):

        def unavailable(*args, **kwargs):

            return False, 503, {}, ""

        self.assertFalse(
            self.check(unavailable).allowed
        )

    def test_user_activity_during_tvh_query(self):

        def changed(endpoint, **kwargs):

            self.idle = 0

            return self.api(
                endpoint, **kwargs
            )

        self.assertEqual(
            self.check(changed).status,
            activity.DEFERRED_USER_ACTIVITY,
        )

    def test_library_started_during_tvh_query(self):

        def changed(endpoint, **kwargs):

            self.conditions[
                "Library.IsScanningVideo"
            ] = True

            return self.api(
                endpoint, **kwargs
            )

        self.assertEqual(
            self.check(changed).status,
            activity.DEFERRED_LIBRARY_ACTIVITY,
        )

    def test_playback_started_during_tvh_query(self):

        def changed(endpoint, **kwargs):

            self.players = [
                {
                    "playerid": 1,
                    "type": "video",
                }
            ]

            return self.api(
                endpoint, **kwargs
            )

        self.assertEqual(
            self.check(changed).status,
            tvh.DEFERRED_KODI_PLAYBACK,
        )

    def test_abort_during_tvh_query(self):

        def changed(endpoint, **kwargs):

            self.abort = True

            return self.api(
                endpoint, **kwargs
            )

        self.assertEqual(
            self.check(changed).status,
            activity.DEFERRED_ABORT,
        )


class FirmwareLegacyActivityTests(
    unittest.TestCase
):

    def setUp(self):

        self.now = int(time.time())

        self.start = self.now + 1200

        self.calls = []

    def api(self, endpoint, **kwargs):

        self.calls.append(endpoint)

        if endpoint == "status/activity":

            return False, 404, {}, ""

        if endpoint == "dvr/entry/grid_upcoming":

            entries = [{
                "enabled": True,
                "sched_status": "scheduled",
                "start_real": self.start,
                "stop_real": self.start + 3600,
            }]

        elif endpoint == "epggrab/config/load":

            return True, 200, {
                "entries": [{
                    "params": [
                        {
                            "id": "cron",
                            "value": "",
                        },
                        {
                            "id": "ota_cron",
                            "value": "",
                        },
                        {
                            "id": "ota_timeout",
                            "value": 900,
                        },
                    ],
                }],
            }, ""

        elif endpoint in (
            "status/subscriptions",
            "status/inputs",
            "mpegts/mux_sched/grid",
        ):

            entries = []

        else:

            raise AssertionError(endpoint)

        return True, 200, {
            "entries": entries,
            "total": len(entries),
        }, ""

    @staticmethod
    def rpc(raw):

        request = json.loads(raw)

        return json.dumps({
            "jsonrpc": "2.0",
            "id": request["id"],
            "result": [],
        })

    def firmware_check(self):

        return activity.check_activity(
            self.rpc,
            lambda _: False,
            lambda: 300,
            self.api,
            lambda: False,
        )

    def test_legacy_default_guard_unchanged(self):

        result = tvh.check_legacy_activity(
            self.api,
            now=self.now,
        )

        self.assertTrue(result.allowed)

    def test_legacy_extended_guard(self):

        result = tvh.check_legacy_activity(
            self.api,
            now=self.now,
            dvr_guard_seconds=1800,
        )

        self.assertEqual(
            result.status,
            tvh.DEFERRED_UPCOMING_RECORDING,
        )

    def test_legacy_firmware_fallback(self):

        result = self.firmware_check()

        self.assertEqual(
            result.status,
            tvh.DEFERRED_UPCOMING_RECORDING,
        )

        self.assertIn(
            "dvr/entry/grid_upcoming",
            self.calls,
        )

    def test_legacy_outside_firmware_guard(self):

        self.start = self.now + 1900

        self.assertTrue(
            self.firmware_check().allowed
        )

    def test_legacy_invalid_guard(self):

        result = tvh.check_legacy_activity(
            self.api,
            now=self.now,
            dvr_guard_seconds=0,
        )

        self.assertFalse(result.allowed)

        self.assertEqual(
            self.calls, []
        )


class FirmwareMaintenanceLockTests(
    unittest.TestCase
):

    def setUp(self):

        self.library = threading.Lock()
        self.pvr = threading.Lock()

    def exclusion(self):

        return activity.maintenance_exclusion(
            self.library,
            self.pvr,
        )

    def test_acquires_both_locks(self):

        with self.exclusion() as result:

            self.assertTrue(
                result.allowed
            )

            self.assertTrue(
                self.library.locked()
            )

            self.assertTrue(
                self.pvr.locked()
            )

        self.assertFalse(
            self.library.locked()
        )

        self.assertFalse(
            self.pvr.locked()
        )

    def test_library_busy(self):

        self.library.acquire()

        try:

            with self.exclusion() as result:

                self.assertFalse(
                    result.allowed
                )

                self.assertFalse(
                    self.pvr.locked()
                )

            self.assertTrue(
                self.library.locked()
            )

        finally:

            self.library.release()

    def test_pvr_busy(self):

        self.pvr.acquire()

        try:

            with self.exclusion() as result:

                self.assertFalse(
                    result.allowed
                )

            self.assertFalse(
                self.library.locked()
            )

            self.assertTrue(
                self.pvr.locked()
            )

        finally:

            self.pvr.release()

    def test_exception_releases_locks(self):

        with self.assertRaises(RuntimeError):

            with self.exclusion() as result:

                self.assertTrue(
                    result.allowed
                )

                raise RuntimeError("test")

        self.assertFalse(
            self.library.locked()
        )

        self.assertFalse(
            self.pvr.locked()
        )

    def test_same_lock_rejected(self):

        with self.assertRaises(
            activity.FirmwareActivityError
        ):

            with activity.maintenance_exclusion(
                self.library,
                self.library,
            ):

                self.fail(
                    "Duplicated lock accepted"
                )

    def test_acquire_exception_releases_first(self):

        class BrokenLock:

            def acquire(self, **kwargs):

                raise RuntimeError("test")

        with self.assertRaises(RuntimeError):

            with activity.maintenance_exclusion(
                self.library,
                BrokenLock(),
            ):

                self.fail(
                    "Broken lock accepted"
                )

        self.assertFalse(
            self.library.locked()
        )


if __name__ == "__main__":
    unittest.main()
