import subprocess
import unittest
from unittest.mock import Mock, patch

from lib import firmware_reboot as reboot
from lib import firmware_install as install
from lib import firmware_reboot_provider as provider
from lib import firmware_policy as policy
from lib import firmware_transaction as tx


class ExternalDBusTests(unittest.TestCase):
    def test_strict_response(self):
        reader = reboot.ExternalDBusReader()
        with patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b"REBOOT_READY\n")
            self.assertTrue(reader.decision().allowed)
            args, kwargs = run.call_args
            self.assertEqual(args[0][:3], ["/usr/bin/python3", "-I", "-B"])
            self.assertEqual(kwargs["timeout"], 15)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_invalid_or_failed_response(self):
        reader = reboot.ExternalDBusReader()
        with patch("subprocess.run") as run:
            for code, output in [(1,b"REBOOT_READY\n"),(-11,b""),(0,b"REBOOT_READY\nextra"),(0,b"")]:
                run.return_value = subprocess.CompletedProcess([], code, output)
                self.assertEqual(reader.decision().status, reboot.UNAVAILABLE)
            run.side_effect = subprocess.TimeoutExpired("probe", 15)
            self.assertEqual(reader.decision().status, reboot.UNAVAILABLE)

    def test_external_reader_delegates_once(self):
        journal = Mock(spec=tx.FirmwareTransaction)
        journal.manager = Mock()
        journal.manager.laboratory = False
        journal.read.return_value = {
            "phase": tx.REBOOT_PENDING,
            "reason": install.REBOOT_REQUEST_INTENT,
            "transaction_id": "test",
            "origin_boot_id": "boot",
        }
        reader = reboot.ExternalDBusReader()
        with patch.object(policy, "RUNTIME_ENABLED", True), patch.object(tx, "read_boot_id", return_value="boot"), patch.object(reader, "decision", return_value=reboot.RebootDecision(reboot.READY)):
            adapter = provider.LogindRebootRequest(journal, reader=reader, abort_requested=lambda: False)
            with patch.object(reader, "request", return_value=install.ACCEPTED) as request:
                self.assertEqual(adapter.request(), install.ACCEPTED)
                self.assertEqual(adapter.request(), install.UNKNOWN)
                request.assert_called_once_with(journal, journal.read.return_value)
