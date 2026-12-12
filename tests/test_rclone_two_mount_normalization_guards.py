import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from lib import constants
from lib import tvheadend_activity as activity
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_normalization_guards as guards
from lib import rclone_two_mount_normalization_recovery as recovery

from test_rclone_mount_isolation import sample_units


BASE = "1 0 8:1 / /storage rw - ext4 /dev/test rw\n"


def legacy_rows():

    return "".join(
        "{} 1 0:{} / {} rw - fuse.rclone {} rw\n".format(
            index + 10, index + 20, target, source
        )
        for index, (target, source)
        in enumerate(guards.TARGETS.items())
    )


class MountTests(unittest.TestCase):

    def test_clear_mounts(self):
        self.assertTrue(guards.mounts_clear(BASE))

    def test_empty_inventory_denied(self):
        self.assertFalse(guards.mounts_clear(""))

    def test_legacy_mounts_healthy(self):
        self.assertTrue(
            guards.legacy_layout_healthy(
                BASE + legacy_rows()
            )
        )

    def test_mounted_not_clear(self):
        self.assertFalse(
            guards.mounts_clear(BASE + legacy_rows())
        )

    def test_missing_mount(self):
        rows = legacy_rows().splitlines(True)
        self.assertFalse(
            guards.legacy_layout_healthy(
                BASE + "".join(rows[1:])
            )
        )

    def test_stacked_mount(self):
        rows = legacy_rows()
        self.assertFalse(
            guards.legacy_layout_healthy(
                BASE + rows + rows.splitlines(True)[0]
            )
        )

    def test_wrong_source(self):
        rows = legacy_rows().replace(
            "users_library_1:tvshows",
            "unexpected:tvshows"
        )
        self.assertFalse(
            guards.legacy_layout_healthy(BASE + rows)
        )

    def test_shared_device(self):
        rows = legacy_rows().replace(
            "0:21", "0:20"
        )
        self.assertFalse(
            guards.legacy_layout_healthy(BASE + rows)
        )

    def test_v2_root_present(self):
        raw = BASE + legacy_rows()
        raw += (
            "99 1 0:99 / /storage/.mnt/cloud/1 "
            "rw - fuse.rclone new rw\n"
        )
        self.assertFalse(
            guards.legacy_layout_healthy(raw)
        )

    def test_nested_mount_present(self):
        raw = BASE + legacy_rows()
        raw += (
            "99 1 0:99 / /storage/.mnt/videos/1/test "
            "rw - tmpfs tmpfs rw\n"
        )
        self.assertFalse(
            guards.legacy_layout_healthy(raw)
        )

    def test_truncated_mountinfo(self):
        self.assertFalse(
            guards.mounts_clear(BASE + "invalid\n")
        )


class ActivityTests(unittest.TestCase):

    def setUp(self):

        self.rpc = Mock(return_value=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": []
        }))

        self.condition = Mock(return_value=False)

        self.data = {
            "current_time": 100000,
            "subscription_count": 0,
            "connection_count": 0,
            "activities": {
                "dvr": 0,
                "ota_grabber": 0,
                "int_grabber": 0,
                "mux_scheduler": 0,
            }
        }

        self.api = Mock(
            return_value=(True, 200, self.data, "")
        )

    def idle(self):

        return guards.runtime_idle(
            self.rpc,
            self.api,
            self.condition
        )

    def test_idle_runtime(self):
        self.assertTrue(self.idle())

    def test_library_busy(self):
        self.condition.return_value = True
        self.assertFalse(self.idle())
        self.api.assert_not_called()

    def test_playback_busy(self):
        self.rpc.return_value = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "result": [{"playerid": 1}]
        })
        self.assertFalse(self.idle())

    def test_recording_busy(self):
        self.data["activities"]["dvr"] = 99999
        self.assertFalse(self.idle())

    def test_upcoming_recording(self):
        self.data["activities"]["dvr"] = 100300
        self.assertFalse(self.idle())

    def test_subscription_busy(self):
        self.data["subscription_count"] = 1
        self.assertFalse(self.idle())

    def test_tvh_unavailable(self):
        self.api.return_value = (
            False, 503, {}, ""
        )
        self.assertFalse(self.idle())

    def test_boot_idle(self):
        self.assertTrue(
            guards.boot_idle(
                self.api,
                process_absent=lambda: True
            )
        )

    def test_boot_kodi_running(self):
        self.assertFalse(
            guards.boot_idle(
                self.api,
                process_absent=lambda: False
            )
        )
        self.api.assert_not_called()

    def test_boot_kodi_starts_during_check(self):
        absent = Mock(side_effect=[True, True, False])
        self.assertFalse(
            guards.boot_idle(
                self.api,
                process_absent=absent
            )
        )

    def test_boot_tvh_unavailable(self):
        self.api.return_value = (
            False, 503, {}, ""
        )
        self.assertFalse(
            guards.boot_idle(
                self.api,
                process_absent=lambda: True
            )
        )


class LayoutTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        for name, content in sample_units().items():
            (self.root / name).write_bytes(content)

    def test_canonical_unit_layout(self):
        self.assertTrue(
            guards.canonical_unit_layout(self.root)
        )

    def test_dropin_remaining(self):

        (
            self.root /
            (rollout.LEGACY_SERVICES[0] + ".d")
        ).mkdir()

        self.assertFalse(
            guards.canonical_unit_layout(self.root)
        )

    def test_v2_unit_remaining(self):

        (
            self.root / rollout.NEW_SERVICES[0]
        ).touch()

        self.assertFalse(
            guards.canonical_unit_layout(self.root)
        )

    def test_changed_unit(self):

        path = self.root / rollout.LEGACY_SERVICES[0]
        path.write_bytes(b"invalid")

        self.assertFalse(
            guards.canonical_unit_layout(self.root)
        )


class EntryTests(unittest.TestCase):

    def test_unauthorized_entry(self):

        with patch.object(recovery, "tick") as tick:

            self.assertEqual(
                guards.run_live(),
                "BLOCKED_NOT_AUTHORIZED"
            )

        tick.assert_not_called()

    def test_operational_callbacks_supplied(self):

        with patch.object(
            guards.os, "geteuid", return_value=0
        ), patch.object(
            recovery, "tick", return_value="NO_PENDING"
        ) as tick:

            result = guards.run_live(
                authorized=True,
                headless=True
            )

        self.assertEqual(result, "NO_PENDING")

        options = tick.call_args.kwargs

        for name in (
            "idle",
            "mounts_clear",
            "layout_verified",
            "live_health"
        ):
            self.assertTrue(callable(options[name]))

    def test_runtime_requires_kodi_callbacks(self):

        with patch.object(
            guards.os, "geteuid", return_value=0
        ), patch.object(recovery, "tick") as tick:

            self.assertEqual(
                guards.run_live(authorized=True),
                "BLOCKED_MISSING_RUNTIME_GUARDS"
            )

        tick.assert_not_called()


if __name__ == "__main__":
    unittest.main()
