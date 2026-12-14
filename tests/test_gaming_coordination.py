import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from lib import fuse_probe, gaming, quiesce

BOOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SESSION = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


class GamingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root = home / "gate"
        self.boot = home / "boot"
        self.boot.write_text(BOOT)
        self.now = 100
        self.safe = False

    def request(self, operation, session=SESSION, boot=BOOT, **args):
        data = {"version": 1, "operation": operation, "boot_id": boot, **args}
        if operation != "capabilities":
            data["session_id"] = session
        return gaming.command(data, self.root, self.boot, lambda: self.now, lambda: self.safe)

    def test_local_usb_hold_across_kodi_lifetime(self):
        for source, sid in (("LOCAL", SESSION), ("USB", OTHER)):
            with quiesce.service(self.root):
                self.assertEqual(self.request("prepare_gaming", sid, source=source, resources=[])["result"], "READY")
                self.assertEqual(self.request("confirm_gaming", sid)["result"], "CONFIRMED")
            self.now += 60
            self.assertEqual(self.request("confirm_gaming", sid)["result"], "CONFIRMED")
            self.assertEqual(self.request("cancel", sid)["reason"], "RECOVERY_UNVERIFIED")
            self.assertEqual(self.request("reconcile", sid)["reason"], "RECOVERY_UNVERIFIED")
            with quiesce.service(self.root), self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    pass
            self.safe = True
            self.assertEqual(self.request("release", sid)["result"], "RELEASED")
            self.assertEqual(self.request("release", sid)["result"], "RELEASED")
            self.safe = False

    def test_drain_past_deadline_requires_real_completion(self):
        with quiesce.service(self.root):
            with quiesce.operation(self.root, worker="test_probe"):
                self.assertEqual(self.request("prepare_gaming", source="LOCAL", resources=[])["result"], "DRAINING")
                self.now += 45
                response = self.request("confirm_gaming")
                self.assertEqual(response["reason"], "DRAIN_DEADLINE")
                self.assertEqual(response["blockers"][0]["worker"], "test_probe")
                self.assertEqual(self.request("status", OTHER)["reason"], "SESSION_OWNED")
                denied = []
                def try_admission():
                    try:
                        with quiesce.operation(self.root):
                            denied.append(False)
                    except BlockingIOError:
                        denied.append(True)
                contender = threading.Thread(target=try_admission)
                contender.start()
                contender.join(2)
                self.assertEqual(denied, [True])
            self.assertEqual(self.request("status")["result"], "READY")
            with self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    pass
            with self.assertRaises(BlockingIOError):
                quiesce.request(SESSION.replace("-", ""), self.root)
            self.assertEqual(self.request("cancel")["result"], "CANCELLED")
            self.assertEqual(self.request("cancel")["result"], "CANCELLED")

    def test_critical_and_async_kodi_job_hold(self):
        with quiesce.service(self.root):
            with quiesce.operation(self.root, classification="CRITICAL_BLOCKER"):
                self.assertEqual(self.request("prepare_gaming", source="LOCAL", resources=[])["reason"], "CRITICAL_WORK")
                pending = quiesce.kodi_job("clean", self.root)
            self.assertEqual(self.request("confirm_gaming")["blockers"][0]["reason"], "KODI_COMPLETION_UNVERIFIED")
            pending.unlink()
            self.assertEqual(self.request("confirm_gaming")["result"], "CONFIRMED")

    def test_cloud_resources_and_boot_fail_closed(self):
        with quiesce.service(self.root):
            result = self.request("prepare_gaming", source="CLOUD", resources=["game-data"])
            self.assertEqual(result["reason"], "CLOUD_RESOURCE_UNVERIFIED")
            self.assertEqual(result["resources"], ["game-data"])
            with quiesce.operation(self.root):
                pass
            self.assertEqual(self.request("prepare_gaming", source="USB", resources=[])["result"], "READY")
            self.boot.write_text(OTHER)
            self.assertEqual(self.request("confirm_gaming")["reason"], "BOOT_MISMATCH")
            self.assertEqual(self.request("reconcile", boot=OTHER)["reason"], "SESSION_BOOT_UNVERIFIED")

    def test_unprivileged_cli_and_busy_gate(self):
        with patch.object(gaming.os, "geteuid", return_value=1000), patch("builtins.print") as output:
            self.assertEqual(gaming.main(), 2)
            self.assertEqual(json.loads(output.call_args.args[0])["reason"], "UNAUTHORIZED")
        with quiesce._lock("admission", 2, self.root):
            self.assertEqual(self.request("status")["reason"], "ADMISSION_BUSY")

    def test_real_probe_isolation_and_slot(self):
        root = self.boot.parent / "data"
        root.mkdir()
        (root / "present").touch()
        self.assertEqual(fuse_probe.run({"action": "list", "path": str(root)}, 2, self.root), ["present"])
        self.assertIs(fuse_probe.run({"action": "clean", "roots": [str(root)], "sample": [str(root / "absent")]},
                                     2, self.root), True)
        with quiesce._lock("fuse-slot", 2, self.root):
            self.assertIsNone(fuse_probe.run({"action": "list", "path": str(root)}, 2, self.root))

    def test_slot_and_lease_survive_call_timeout(self):
        child_module = self.boot.parent / "slow_probe.py"
        child_module.write_text("import sys, time\nsys.stdin.read()\ntime.sleep(10)\n")
        original = fuse_probe.subprocess.Popen
        # Model a child stuck across the caller timeout without relying on FUSE or signal delivery.
        def spawn(*args, **kwargs):
            proc = original(*args, **kwargs)
            self.addCleanup(proc.wait, 3)
            self.addCleanup(os.kill, proc.pid, 9)
            proc.kill = lambda: None
            return proc
        request = {"action": "list", "path": "/unused"}
        with quiesce.service(self.root), patch.object(fuse_probe, "__file__", str(child_module)), \
                patch.object(fuse_probe.subprocess, "Popen", side_effect=spawn) as process:
            self.assertIsNone(fuse_probe.run(request, .1, self.root))
            self.assertIsNone(fuse_probe.run(request, .1, self.root))
            self.assertEqual(process.call_count, 1)
            result = self.request("prepare_gaming", source="LOCAL", resources=[])
            self.assertEqual(result["result"], "DRAINING")
            self.assertEqual(result["blockers"][0]["state"], "caller_timeout")
            self.assertTrue(result["blockers"][0]["children"])
            self.now += 16
            self.assertEqual(self.request("confirm_gaming")["result"], "BLOCKED")


class LocalRecoveryProofTest(unittest.TestCase):
    def test_requires_real_kodi_and_empty_gaming_cgroups(self):
        kodi = {"LoadState": "loaded", "ActiveState": "active", "MainPID": "42",
                "ControlGroup": "/system.slice/kodi.service", "Job": "0"}
        game = {"LoadState": "not-found", "ActiveState": "inactive"}
        states = lambda: [kodi, game, game]
        def processes(groups):
            return {group: ["kodi.bin"] if group == kodi["ControlGroup"] else [] for group in groups}
        self.assertTrue(gaming.recovery_safe(states, processes))

        def lingering(groups):
            report = processes(groups)
            report[groups[-1]].append("runtime")
            return report
        self.assertFalse(gaming.recovery_safe(states, lingering))
        self.assertFalse(gaming.recovery_safe(states, lambda groups: {group: [] for group in groups}))
