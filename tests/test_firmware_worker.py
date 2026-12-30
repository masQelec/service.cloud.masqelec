# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from types import SimpleNamespace
from unittest.mock import Mock, patch

from lib import firmware_cycle as cycle
from lib import firmware_policy as policy
from lib import firmware_worker as worker


class FirmwareWorkerTests(unittest.TestCase):

    def setUp(self):

        self.timestamp = 100.0

        self.coordinator = Mock(
            spec=cycle.FirmwareCycle
        )

        self.coordinator.manager = SimpleNamespace(
            laboratory=True
        )

        self.coordinator.run_cycle.return_value = (
            cycle.CycleResult(
                "TEST_RESULT",
                next_delay_seconds=60,
            )
        )

        self.factory = Mock(
            return_value=self.coordinator
        )

        self.abort = Mock(return_value=False)

    def build(self, **overrides):

        options = {
            "coordinator_factory": self.factory,
            "abort_requested": self.abort,
            "laboratory": True,
            "clock": lambda: self.timestamp,
        }

        options.update(overrides)

        return worker.FirmwareWorker(
            **options
        )

    def test_production_disabled_no_factory(self):

        instance = self.build(
            laboratory=False
        )

        self.assertEqual(
            instance.tick().status,
            worker.DISABLED,
        )

        self.factory.assert_not_called()

    def test_abort_no_factory(self):

        self.abort.return_value = True

        instance = self.build()

        self.assertEqual(
            instance.tick().status,
            worker.DEFERRED_ABORT,
        )

        self.factory.assert_not_called()

    def test_abort_exception_fails_closed(self):

        self.abort.side_effect = RuntimeError()

        self.assertEqual(
            self.build().tick().status,
            worker.DEFERRED_ABORT,
        )

        self.factory.assert_not_called()

    def test_worker_cycle(self):

        instance = self.build()

        self.assertEqual(
            instance.tick().status,
            "TEST_RESULT",
        )

        self.factory.assert_called_once()

        self.coordinator.run_cycle.assert_called_once_with(
            authorized=True
        )

    def test_worker_respects_interval(self):

        instance = self.build()

        instance.tick()

        self.timestamp += 59

        self.assertEqual(
            instance.tick().status,
            worker.DEFERRED_INTERVAL,
        )

        self.coordinator.run_cycle.assert_called_once()

    def test_worker_reuses_coordinator(self):

        instance = self.build()

        instance.tick()

        self.timestamp += 60

        instance.tick()

        self.factory.assert_called_once()

        self.assertEqual(
            self.coordinator.run_cycle.call_count,
            2,
        )

    def test_initialization_failure_backoff(self):

        self.factory.side_effect = RuntimeError()

        instance = self.build()

        result = instance.tick()

        self.assertEqual(
            result.status,
            worker.INITIALIZATION_FAILED,
        )

        self.assertEqual(
            result.next_delay_seconds,
            300,
        )

        self.timestamp += 60

        self.assertEqual(
            instance.tick().status,
            worker.DEFERRED_INTERVAL,
        )

        self.factory.assert_called_once()

    def test_initialization_retry(self):

        self.factory.side_effect = [
            RuntimeError(),
            self.coordinator,
        ]

        instance = self.build()

        instance.tick()

        self.timestamp += 300

        self.assertEqual(
            instance.tick().status,
            "TEST_RESULT",
        )

        self.assertEqual(
            self.factory.call_count,
            2,
        )

    def test_cycle_exception_backoff(self):

        self.coordinator.run_cycle.side_effect = (
            RuntimeError()
        )

        instance = self.build()

        result = instance.tick()

        self.assertEqual(
            result.status,
            worker.CYCLE_FAILED,
        )

        self.assertEqual(
            result.next_delay_seconds,
            300,
        )

    def test_invalid_coordinator_rejected(self):

        self.factory.return_value = object()

        self.assertEqual(
            self.build().tick().status,
            worker.INITIALIZATION_FAILED,
        )

    def test_wrong_coordinator_mode_rejected(self):

        self.coordinator.manager.laboratory = False

        self.assertEqual(
            self.build().tick().status,
            worker.INITIALIZATION_FAILED,
        )

        self.coordinator.run_cycle.assert_not_called()

    def test_invalid_cycle_response(self):

        self.coordinator.run_cycle.return_value = True

        self.assertEqual(
            self.build().tick().status,
            worker.CYCLE_FAILED,
        )

    def test_invalid_cycle_delay(self):

        self.coordinator.run_cycle.return_value = (
            cycle.CycleResult(
                "INVALID",
                next_delay_seconds=0,
            )
        )

        self.assertEqual(
            self.build().tick().status,
            worker.CYCLE_FAILED,
        )

    def test_runtime_change_blocks_existing_worker(self):

        instance = self.build()

        instance.tick()

        self.timestamp += 60

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        ):

            self.assertEqual(
                instance.tick().status,
                worker.DISABLED,
            )

        self.coordinator.run_cycle.assert_called_once()

    def test_clock_regression_rejected(self):

        instance = self.build()

        instance.tick()

        self.timestamp -= 1

        with self.assertRaises(
            worker.FirmwareWorkerError
        ):

            instance.tick()


if __name__ == "__main__":
    unittest.main()
