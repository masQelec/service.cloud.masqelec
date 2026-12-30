# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from dataclasses import replace
from unittest.mock import patch

from lib import firmware_install as install
from lib import firmware_policy as policy
from lib import firmware_reboot as reboot


def ready_snapshot():

    return reboot.RebootSnapshot(
        capability="yes",
        preparing=False,
        scheduled_action="",
        scheduled_timestamp=(
            reboot.NO_SCHEDULE_TIMESTAMP
        ),
        system_state="running",
        jobs=(),
        inhibitors=(),
    )


class FirmwareRebootPolicyTests(unittest.TestCase):

    def check(self, expected, **changes):

        snapshot = replace(
            ready_snapshot(),
            **changes,
        )

        result = reboot.evaluate_snapshot(
            snapshot
        )

        self.assertEqual(
            result.status,
            expected,
        )

        self.assertEqual(
            result.allowed,
            expected == reboot.READY,
        )

    def test_ready(self):

        self.check(reboot.READY)

    def test_reboot_denied(self):

        self.check(
            reboot.DENIED,
            capability="no",
        )

    def test_interactive_challenge_denied(self):

        self.check(
            reboot.DENIED,
            capability="challenge",
        )

    def test_unavailable_capability(self):

        self.check(
            reboot.DENIED,
            capability="na",
        )

    def test_shutdown_preparing(self):

        self.check(
            reboot.PENDING,
            preparing=True,
        )

    def test_scheduled_reboot(self):

        self.check(
            reboot.PENDING,
            scheduled_action="reboot",
            scheduled_timestamp=123456,
        )

    def test_scheduled_poweroff(self):

        self.check(
            reboot.PENDING,
            scheduled_action="poweroff",
            scheduled_timestamp=123456,
        )

    def test_inconsistent_schedule(self):

        self.check(
            reboot.UNAVAILABLE,
            scheduled_timestamp=0,
        )

    def test_stopping(self):

        self.check(
            reboot.PENDING,
            system_state="stopping",
        )

    def test_reboot_job(self):

        self.check(
            reboot.PENDING,
            jobs=("reboot.target",),
        )

    def test_shutdown_job(self):

        self.check(
            reboot.PENDING,
            jobs=("shutdown.target",),
        )

    def test_poweroff_job(self):

        self.check(
            reboot.PENDING,
            jobs=("poweroff.target",),
        )

    def test_other_job(self):

        self.check(
            reboot.BUSY,
            jobs=("kodi.service",),
        )

    def test_degraded_system(self):

        self.check(
            reboot.BUSY,
            system_state="degraded",
        )

    def test_sleep_inhibitor_allowed(self):

        self.check(
            reboot.READY,
            inhibitors=(
                reboot.Inhibitor(
                    "sleep", "delay"
                ),
            ),
        )

    def test_shutdown_block_inhibitor(self):

        self.check(
            reboot.INHIBITED,
            inhibitors=(
                reboot.Inhibitor(
                    "shutdown", "block"
                ),
            ),
        )

    def test_shutdown_delay_inhibitor(self):

        self.check(
            reboot.INHIBITED,
            inhibitors=(
                reboot.Inhibitor(
                    "shutdown", "delay"
                ),
            ),
        )

    def test_combined_inhibitor(self):

        self.check(
            reboot.INHIBITED,
            inhibitors=(
                reboot.Inhibitor(
                    "sleep:shutdown",
                    "delay",
                ),
            ),
        )

    def test_invalid_boolean(self):

        self.check(
            reboot.UNAVAILABLE,
            preparing=0,
        )

    def test_invalid_timestamp(self):

        self.check(
            reboot.UNAVAILABLE,
            scheduled_timestamp=True,
        )

    def test_invalid_jobs(self):

        self.check(
            reboot.UNAVAILABLE,
            jobs=(None,),
        )

    def test_invalid_inhibitor(self):

        self.check(
            reboot.UNAVAILABLE,
            inhibitors=("shutdown",),
        )


class FirmwareRebootAdapterTests(unittest.TestCase):

    def setUp(self):

        self.snapshot = ready_snapshot()
        self.abort = False
        self.calls = 0

        self.adapter = reboot.RebootAdapter(
            snapshot_provider=lambda: self.snapshot,
            request_provider=self.request_provider,
            abort_requested=lambda: self.abort,
            laboratory=True,
        )

    def request_provider(self):

        self.calls += 1

        return None

    def test_requires_laboratory(self):

        with self.assertRaises(
            reboot.FirmwareRebootError
        ):

            reboot.RebootAdapter(
                snapshot_provider=ready_snapshot,
                request_provider=self.request_provider,
                abort_requested=lambda: False,
            )

    def test_runtime_enabled_blocks(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            with self.assertRaises(
                reboot.FirmwareRebootError
            ):

                self.adapter.request()

        self.assertEqual(self.calls, 0)

    def test_accepted(self):

        self.assertEqual(
            self.adapter.request(),
            install.ACCEPTED,
        )

        self.assertEqual(self.calls, 1)

    def test_no_duplicate_request(self):

        self.adapter.request()

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 1)

    def test_capability_rejection(self):

        self.snapshot = replace(
            self.snapshot,
            capability="no",
        )

        self.assertEqual(
            self.adapter.request(),
            install.REJECTED,
        )

        self.assertEqual(self.calls, 0)

    def test_inhibitor_rejection(self):

        self.snapshot = replace(
            self.snapshot,
            inhibitors=(
                reboot.Inhibitor(
                    "shutdown", "block"
                ),
            ),
        )

        self.assertEqual(
            self.adapter.request(),
            install.REJECTED,
        )

        self.assertEqual(self.calls, 0)

    def test_existing_shutdown_preserved(self):

        self.snapshot = replace(
            self.snapshot,
            preparing=True,
        )

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 0)

    def test_existing_schedule_preserved(self):

        self.snapshot = replace(
            self.snapshot,
            scheduled_action="reboot",
            scheduled_timestamp=123456,
        )

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 0)

    def test_abort_before_request(self):

        self.abort = True

        self.assertEqual(
            self.adapter.request(),
            install.REJECTED,
        )

        self.assertEqual(self.calls, 0)

    def test_invalid_abort_before_request(self):

        self.abort = None

        self.assertEqual(
            self.adapter.request(),
            install.REJECTED,
        )

        self.assertEqual(self.calls, 0)

    def test_snapshot_failure_is_unknown(self):

        def failing():

            raise TimeoutError("test")

        self.adapter.snapshot_provider = failing

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 0)

    def test_timeout_after_invocation(self):

        def failing():

            self.calls += 1

            raise TimeoutError("test")

        self.adapter.request_provider = failing

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 1)

    def test_connection_loss_after_invocation(self):

        def failing():

            self.calls += 1

            raise ConnectionError("test")

        self.adapter.request_provider = failing

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(self.calls, 1)

    def test_unexpected_reply(self):

        self.adapter.request_provider = (
            lambda: True
        )

        self.assertEqual(
            self.adapter.request(),
            install.UNKNOWN,
        )

        self.assertTrue(
            self.adapter.attempted
        )

    def test_failed_abort_provider(self):

        def failing():

            raise RuntimeError("test")

        self.adapter.abort_requested = failing

        self.assertEqual(
            self.adapter.request(),
            install.REJECTED,
        )

        self.assertEqual(self.calls, 0)


class FirmwareRebootReadOnlyTests(unittest.TestCase):

    def test_unavailable_bus(self):

        class FakeDBus:

            @staticmethod
            def SystemBus(**kwargs):

                raise RuntimeError("test")

        reader = reboot.DBusReadOnly(
            dbus_module=FakeDBus,
        )

        self.assertEqual(
            reader.decision().status,
            reboot.UNAVAILABLE,
        )

    def test_invalid_snapshot(self):

        self.assertEqual(
            reboot.evaluate_snapshot(None).status,
            reboot.UNAVAILABLE,
        )

    def test_no_real_reboot_method(self):

        self.assertFalse(
            hasattr(
                reboot.DBusReadOnly,
                "request",
            )
        )



class FirmwareDBusOwnerTests(unittest.TestCase):

    class FakeDBus:

        class String(str):
            pass

    class FakeBus:

        def __init__(self, response):

            self.response = response
            self.calls = []

        def get_name_owner(self, service):

            raise AssertionError(
                "INCOMPATIBLE_METHOD_CALLED"
            )

        def call_blocking(self, *args, **kwargs):

            self.calls.append((args, kwargs))

            if isinstance(self.response, Exception):

                raise self.response

            return self.response

    def setUp(self):

        self.reader = reboot.DBusReadOnly(
            dbus_module=self.FakeDBus,
        )

    def test_owner_query_uses_call_blocking(self):

        bus = self.FakeBus(
            self.FakeDBus.String(":1.4")
        )

        owner = self.reader.get_name_owner(
            bus,
            reboot.LOGIN_SERVICE,
            5,
        )

        self.assertEqual(str(owner), ":1.4")

        self.assertEqual(
            len(bus.calls),
            1,
        )

        args, kwargs = bus.calls[0]

        self.assertEqual(
            args,
            (
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetNameOwner",
                "s",
                (reboot.LOGIN_SERVICE,),
            ),
        )

        self.assertEqual(
            kwargs,
            {"timeout": 5},
        )

    def test_invalid_owner_rejected(self):

        bus = self.FakeBus(
            self.FakeDBus.String(
                "org.freedesktop.login1"
            )
        )

        with self.assertRaisesRegex(
            reboot.FirmwareRebootError,
            "INVALID_DBUS_OWNER",
        ):

            self.reader.get_name_owner(
                bus,
                reboot.LOGIN_SERVICE,
                5,
            )

    def test_invalid_owner_type_rejected(self):

        bus = self.FakeBus(":1.4")

        with self.assertRaises(
            reboot.FirmwareRebootError
        ):

            self.reader.get_name_owner(
                bus,
                reboot.LOGIN_SERVICE,
                5,
            )

    def test_owner_timeout_propagated(self):

        bus = self.FakeBus(
            TimeoutError("test")
        )

        with self.assertRaises(TimeoutError):

            self.reader.get_name_owner(
                bus,
                reboot.LOGIN_SERVICE,
                5,
            )

        self.assertEqual(
            len(bus.calls),
            1,
        )


if __name__ == "__main__":
    unittest.main()
