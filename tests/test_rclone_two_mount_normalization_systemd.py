import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from lib import (
    rclone_two_mount_normalization_systemd as sd
)


class FakeSystemd:

    def __init__(self):
        self.events = []
        self.failure = None

        self.states = {}

        for unit in sd.LEGACY:
            self.states[unit] = self.state(
                active=True, enabled=True
            )

        for unit in sd.V2:
            self.states[unit] = self.state(
                active=False, enabled=False,
                missing=True
            )

    @staticmethod
    def state(
        active=False, enabled=False, missing=False
    ):
        return {
            "LoadState": (
                "not-found" if missing else "loaded"
            ),
            "ActiveState": (
                "active" if active else "inactive"
            ),
            "SubState": (
                "running" if active else "dead"
            ),
            "MainPID": "123" if active else "0",
            "ControlPID": "0",
            "UnitFileState": (
                "" if missing else
                "enabled" if enabled else "disabled"
            ),
            "NeedDaemonReload": "no",
        }

    @staticmethod
    def result(rc=0, stdout=b""):
        return SimpleNamespace(
            returncode=rc,
            stdout=stdout
        )

    def invoke(self, args):
        assert args[0] == "systemctl"

        op = args[1]

        if op == "show":
            state = self.states[args[2]]

            raw = "".join(
                f"{key}={value}\n"
                for key, value in state.items()
            )

            return self.result(stdout=raw.encode())

        unit = args[2] if len(args) == 3 else None

        self.events.append((op, unit))

        if self.failure == (op, unit):
            return self.result(1)

        if op == "daemon-reload":
            assert unit is None

            for state in self.states.values():
                state["NeedDaemonReload"] = "no"

            return self.result()

        assert unit in sd.LEGACY

        state = self.states[unit]

        if op == "disable":
            state["UnitFileState"] = "disabled"

        elif op == "enable":
            state["UnitFileState"] = "enabled"

        elif op == "stop":
            state.update({
                "ActiveState": "inactive",
                "SubState": "dead",
                "MainPID": "0",
            })

        elif op == "start":
            state.update({
                "ActiveState": "active",
                "SubState": "running",
                "MainPID": "123",
            })

        else:
            raise AssertionError(op)

        return self.result()


class NormalizationSystemdTests(unittest.TestCase):

    def setUp(self):
        self.system = FakeSystemd()

        self.exclusive = Mock(return_value=True)
        self.writers = Mock(return_value=True)
        self.mounts = Mock(return_value=True)
        self.authorized = Mock(return_value=False)
        self.canonical = Mock(return_value=True)
        self.layout = Mock(return_value=True)
        self.health = Mock(return_value=True)

        self.adapter = sd.NormalizationSystemd(
            enabled=True,
            exclusive=self.exclusive,
            writers_allowed=self.writers,
            mounts_clear=self.mounts,
            start_authorized=self.authorized,
            canonical_safe=self.canonical,
            layout_verified=self.layout,
            live_health=self.health,
            invoke=self.system.invoke,
        )

    def frozen(self):
        self.assertTrue(self.adapter.freeze_writers())
        self.system.events.clear()

    def authorize(self):
        self.authorized.return_value = True

    def test_freeze_disables_before_stop(self):
        self.assertTrue(self.adapter.freeze_writers())

        self.assertEqual(
            self.system.events,
            [("disable", u) for u in sd.LEGACY]
            + [("stop", u) for u in sd.LEGACY]
        )

        self.assertTrue(self.adapter.writers_frozen())
        self.writers.assert_called_with(())

    def test_disabled_operator_performs_no_io(self):
        self.adapter.enabled = False
        self.adapter.invoke = Mock(
            side_effect=AssertionError("unexpected IO")
        )

        self.assertFalse(self.adapter.freeze_writers())
        self.assertFalse(self.adapter.writers_frozen())
        self.assertFalse(self.adapter.start_canonical())
        self.assertFalse(self.adapter.verify_live())

        self.adapter.invoke.assert_not_called()

    def test_missing_lifecycle_ownership(self):
        self.exclusive.return_value = False

        self.assertFalse(self.adapter.freeze_writers())
        self.assertEqual(self.system.events, [])

    def test_v2_running_blocks_freeze(self):
        self.system.states[sd.V2[0]] = (
            self.system.state(active=True, enabled=True)
        )

        self.assertFalse(self.adapter.freeze_writers())
        self.assertEqual(self.system.events, [])

    def test_v2_enabled_but_inactive_blocks(self):
        self.system.states[sd.V2[0]] = (
            self.system.state(active=False, enabled=True)
        )

        self.assertFalse(self.adapter.freeze_writers())
        self.assertEqual(self.system.events, [])

    def test_unknown_unit_state_blocks(self):
        unit = sd.LEGACY[-1]

        self.system.states[unit]["ActiveState"] = "unknown"

        self.assertFalse(self.adapter.freeze_writers())
        self.assertEqual(self.system.events, [])

    def test_foreign_writer_blocks_before_stop(self):
        self.writers.return_value = False

        self.assertFalse(self.adapter.freeze_writers())
        self.assertEqual(self.system.events, [])

    def test_mount_remaining_blocks_frozen_confirmation(self):
        self.mounts.return_value = False

        self.assertFalse(self.adapter.freeze_writers())
        self.assertFalse(self.adapter.writers_frozen())

    def test_failed_disable_never_starts_anything(self):
        self.system.failure = (
            "disable", sd.LEGACY[1]
        )

        self.assertFalse(self.adapter.freeze_writers())

        self.assertFalse(any(
            op in ("start", "stop")
            for op, _ in self.system.events
        ))

    def test_failed_stop_is_recoverable(self):
        self.system.failure = (
            "stop", sd.LEGACY[1]
        )

        self.assertFalse(self.adapter.freeze_writers())

        self.system.failure = None

        self.assertTrue(self.adapter.freeze_writers())

    def test_no_start_without_durable_authorization(self):
        self.frozen()

        self.assertFalse(self.adapter.start_canonical())
        self.assertEqual(self.system.events, [])

    def test_invalid_canonical_blocks_start(self):
        self.frozen()
        self.authorize()
        self.canonical.return_value = False

        self.assertFalse(self.adapter.start_canonical())
        self.assertEqual(self.system.events, [])

    def test_effective_layout_mismatch_blocks_start(self):
        self.frozen()
        self.authorize()
        self.layout.return_value = False

        self.assertFalse(self.adapter.start_canonical())

        self.assertEqual(
            self.system.events,
            [("daemon-reload", None)]
        )

    def test_start_then_verify(self):
        self.frozen()
        self.authorize()

        self.assertTrue(self.adapter.start_canonical())
        self.assertTrue(self.adapter.verify_live())

        self.assertEqual(
            self.system.events[0],
            ("daemon-reload", None)
        )

        for unit in sd.LEGACY:
            self.assertIn(
                ("enable", unit),
                self.system.events
            )
            self.assertIn(
                ("start", unit),
                self.system.events
            )

    def test_partial_start_resumes_without_restart(self):
        self.frozen()
        self.authorize()

        self.system.failure = (
            "start", sd.LEGACY[2]
        )

        self.assertFalse(self.adapter.start_canonical())

        self.system.failure = None
        self.system.events.clear()

        self.assertTrue(self.adapter.start_canonical())

        for unit in sd.LEGACY[:2]:
            self.assertNotIn(
                ("start", unit),
                self.system.events
            )
            self.assertNotIn(
                ("stop", unit),
                self.system.events
            )

        self.assertTrue(self.adapter.verify_live())

    def test_already_running_is_not_restarted(self):
        self.frozen()
        self.authorize()

        self.assertTrue(self.adapter.start_canonical())

        self.system.events.clear()

        self.assertTrue(self.adapter.start_canonical())

        self.assertEqual(
            self.system.events,
            [("daemon-reload", None)]
        )

    def test_mount_health_must_be_verified(self):
        self.frozen()
        self.authorize()

        self.assertTrue(self.adapter.start_canonical())

        self.health.return_value = False

        self.assertFalse(self.adapter.verify_live())

    def test_forbidden_units_and_operations(self):
        for operation, unit in (
            ("stop", "kodi.service"),
            ("stop", "service.tvheadend43.service"),
            ("start", sd.V2[0]),
            ("restart", sd.LEGACY[0]),
            ("daemon-reload", sd.LEGACY[0]),
        ):
            with self.assertRaises(ValueError):
                self.adapter._control(operation, unit)

        self.assertEqual(self.system.events, [])

    def test_incomplete_status_is_rejected(self):
        self.adapter.invoke = Mock(
            return_value=self.system.result(
                stdout=b"ActiveState=inactive\n"
            )
        )

        self.assertFalse(self.adapter.writers_frozen())

    def test_invalid_pid_is_rejected(self):
        self.system.states[sd.LEGACY[0]][
            "MainPID"
        ] = "unknown"

        self.assertFalse(self.adapter.freeze_writers())

        self.assertEqual(self.system.events, [])


if __name__ == "__main__":
    unittest.main()
