# -*- coding: utf-8 -*-

import unittest

from firmware_lab_fixture import use_lab_mode as setUpModule

from types import SimpleNamespace
from unittest.mock import Mock, patch

from lib import firmware_install as install
from lib import firmware_policy as policy
from lib import firmware_reboot as reboot
from lib import firmware_reboot_provider as provider
from lib import firmware_transaction as tx


class FirmwareRebootProviderTests(unittest.TestCase):

    def setUp(self):

        self.manager = Mock()

        self.manager.laboratory = False

        self.journal = Mock(
            spec=tx.FirmwareTransaction
        )

        self.journal.manager = self.manager

        self.data = {
            "phase": tx.REBOOT_PENDING,
            "reason": install.REBOOT_REQUEST_INTENT,
            "transaction_id": "test-transaction",
            "origin_boot_id": "test-boot",
        }

        self.journal.read.side_effect = (
            lambda: dict(self.data)
        )

        self.reader = Mock(
            spec=reboot.DBusReadOnly
        )

        self.reader.decision.return_value = (
            reboot.RebootDecision(reboot.READY)
        )

        self.reader.get_name_owner.return_value = ":1.4"

        self.snapshot = reboot.RebootSnapshot(
            capability="yes",
            preparing=False,
            scheduled_action="",
            scheduled_timestamp=(1 << 64) - 1,
            system_state="running",
            jobs=(),
            inhibitors=(),
        )

        self.reader.read_snapshot.return_value = (
            self.snapshot
        )

        self.bus = Mock()

        self.bus.call_blocking.return_value = None

        self.reader.dbus = SimpleNamespace(
            SystemBus=Mock(
                return_value=self.bus
            ),
            Boolean=lambda value: value,
        )

        self.abort = Mock(return_value=False)

        self.runtime = patch.object(
            policy,
            "RUNTIME_ENABLED",
            True,
        )

        self.runtime.start()

        self.addCleanup(self.runtime.stop)

        self.boot = patch.object(
            tx,
            "read_boot_id",
            return_value="test-boot",
        )

        self.boot.start()

        self.addCleanup(self.boot.stop)

    def build(self):

        return provider.LogindRebootRequest(
            self.journal,
            reader=self.reader,
            abort_requested=self.abort,
        )

    def test_production_disabled(self):

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            False,
        ):

            with self.assertRaises(
                provider.FirmwareRebootProviderError
            ):

                self.build()

    def test_laboratory_not_allowed(self):

        self.manager.laboratory = True

        with self.assertRaises(
            provider.FirmwareRebootProviderError
        ):

            self.build()

    def test_request_success(self):

        result = self.build().request()

        self.assertEqual(
            result,
            install.ACCEPTED,
        )

        self.bus.call_blocking.assert_called_once_with(
            ":1.4",
            reboot.LOGIN_PATH,
            reboot.LOGIN_IFACE,
            "Reboot",
            "b",
            (False,),
            timeout=10,
        )

        self.bus.close.assert_called_once()

    def test_duplicate_request_not_sent(self):

        adapter = self.build()

        self.assertEqual(
            adapter.request(),
            install.ACCEPTED,
        )

        self.assertEqual(
            adapter.request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_called_once()

    def test_timeout_remains_unknown(self):

        adapter = self.build()

        self.bus.call_blocking.side_effect = (
            TimeoutError()
        )

        self.assertEqual(
            adapter.request(),
            install.UNKNOWN,
        )

        self.assertEqual(
            adapter.request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_called_once()

        self.bus.close.assert_called_once()

    def test_wrong_boot_rejected(self):

        self.data["origin_boot_id"] = "old-boot"

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_wrong_phase_rejected(self):

        self.data["phase"] = tx.STAGED

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_wrong_reason_rejected(self):

        self.data["reason"] = (
            install.REBOOT_REQUEST_UNKNOWN
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_revoked_release_blocks_request(self):

        self.journal.require_current_release.side_effect = (
            RuntimeError()
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_external_shutdown_no_request(self):

        self.reader.decision.return_value = (
            reboot.RebootDecision(reboot.PENDING)
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_unavailable_state_no_request(self):

        self.reader.decision.return_value = (
            reboot.RebootDecision(reboot.UNAVAILABLE)
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_inhibited_no_request(self):

        self.reader.decision.return_value = (
            reboot.RebootDecision(reboot.INHIBITED)
        )

        self.assertEqual(
            self.build().request(),
            install.REJECTED,
        )

        self.bus.call_blocking.assert_not_called()

    def test_abort_no_request(self):

        self.abort.return_value = True

        self.assertEqual(
            self.build().request(),
            install.REJECTED,
        )

        self.bus.call_blocking.assert_not_called()

    def test_owner_changed_no_request(self):

        self.reader.get_name_owner.side_effect = (
            ":1.4",
            ":1.5",
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_lock_required(self):

        self.manager.require_lock.side_effect = (
            RuntimeError()
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_runtime_disabled_after_construction(self):

        adapter = self.build()

        with patch.object(
            policy,
            "RUNTIME_ENABLED",
            False,
        ):

            self.assertEqual(
                adapter.request(),
                install.UNKNOWN,
            )

        self.bus.call_blocking.assert_not_called()

    def test_unexpected_response_unknown(self):

        self.bus.call_blocking.return_value = True

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

    def test_second_snapshot_failure_no_request(self):

        self.reader.read_snapshot.side_effect = (
            RuntimeError()
        )

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()

    def test_journal_changed_no_request(self):

        original = dict(self.data)

        changed = dict(self.data)

        changed["reason"] = (
            install.REBOOT_REQUEST_UNKNOWN
        )

        self.journal.read.side_effect = [
            original,
            changed,
        ]

        self.assertEqual(
            self.build().request(),
            install.UNKNOWN,
        )

        self.bus.call_blocking.assert_not_called()


if __name__ == "__main__":
    unittest.main()
