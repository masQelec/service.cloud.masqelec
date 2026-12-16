import io
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from lib import fuse_probe, gaming, quiesce

BOOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SESSION = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
FIRST_INVOCATION = "a" * 32
NEXT_INVOCATION = "b" * 32


class GamingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root = home / "gate"
        self.boot = home / "boot"
        self.boot.write_text(BOOT)
        self.now = 100
        self.restored = None

    def request(self, operation, session=SESSION, boot=BOOT, **args):
        data = {"version": 1, "operation": operation, "boot_id": boot, **args}
        if operation != "capabilities":
            data["session_id"] = session
        return gaming.command(data, self.root, self.boot, lambda: self.now,
                              lambda: self.restored, lambda: FIRST_INVOCATION)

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
            self.restored = FIRST_INVOCATION
            self.assertEqual(self.request("release", sid)["reason"], "RECOVERY_UNVERIFIED")
            self.restored = NEXT_INVOCATION
            self.assertEqual(self.request("release", sid)["result"], "RELEASED")
            self.assertEqual(self.request("release", sid)["result"], "RELEASED")
            self.restored = None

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

    def test_v1_status_keeps_storage_schema_closed(self):
        original = {"link": "UP", "route": "AVAILABLE", "internet": "UNKNOWN",
                    "dns": "UNKNOWN", "config_https": "UNKNOWN",
                    "onedrive_https": "UNKNOWN", "oauth": "UNKNOWN",
                    "presence": "PRESENT", "mount_health": "UNVERIFIED"}
        internal = dict(original, gaming_presence="PRESENT_READ_ONLY",
                        gaming_mount_health="UNVERIFIED", gaming_view="VIEW_PRESENT_RO_UNVERIFIED")
        with patch.object(gaming.storage_observation, "read", return_value=internal):
            self.assertEqual(self.request("status")["storage"], original)
            with quiesce.service(self.root):
                self.assertEqual(self.request("prepare_gaming", source="LOCAL",
                                              resources=[])["result"], "READY")
                self.assertEqual(self.request("status")["storage"], original)
                self.assertEqual(self.request("cancel")["result"], "CANCELLED")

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
        self.assertEqual(fuse_probe.run({"action": "list", "path": str(root)}, 2, self.root, online=lambda: True), ["present"])
        self.assertIs(fuse_probe.run({"action": "clean", "roots": [str(root)], "sample": [str(root / "absent")]},
                                     2, self.root, online=lambda: True), True)
        with quiesce._lock("fuse-slot", 2, self.root):
            self.assertIsNone(fuse_probe.run({"action": "list", "path": str(root)}, 2, self.root, online=lambda: True))

    def test_offline_start_without_probe_and_with_stuck_probe(self):
        request = {"action": "list", "path": "/unused"}
        with quiesce.service(self.root), patch.object(fuse_probe, "_spawn") as spawn:
            self.assertIsNone(fuse_probe.run(request, .1, self.root, online=lambda: False))
            for source, sid in (("LOCAL", SESSION), ("USB", OTHER)):
                self.assertEqual(self.request("prepare_gaming", sid, source=source, resources=[])["result"], "READY")
                self.assertEqual(self.request("cancel", sid)["result"], "CANCELLED")
            spawn.assert_not_called()

    def test_slot_and_lease_survive_call_timeout(self):
        child_module = self.boot.parent / "slow_probe.py"
        child_module.write_text("import sys, time\nsys.stdin.read()\ntime.sleep(10)\n")
        original = fuse_probe.subprocess.Popen
        children = []
        # Model a child stuck across the caller timeout without relying on FUSE or signal delivery.
        def spawn(*args, **kwargs):
            proc = original(*args, **kwargs)
            children.append(proc)
            self.addCleanup(proc.wait, 3)
            self.addCleanup(lambda: os.kill(proc.pid, 9) if proc.poll() is None else None)
            proc.kill = lambda: None
            return proc
        request = {"action": "list", "path": "/unused"}
        with quiesce.service(self.root), patch.object(fuse_probe, "__file__", str(child_module)), \
                patch.object(fuse_probe.subprocess, "Popen", side_effect=spawn) as process:
            with quiesce.operation(self.root, worker="library"):
                self.assertIsNone(fuse_probe.run(request, .1, self.root, online=lambda: True))
            self.assertIsNone(fuse_probe.run(request, .1, self.root, online=lambda: False))
            self.assertIsNone(fuse_probe.run(request, .1, self.root, online=lambda: True))
            self.assertEqual(process.call_count, 1)
            result = self.request("prepare_gaming", source="LOCAL", resources=[])
            self.assertEqual(result["result"], "DRAINING")
            self.assertEqual(result["blockers"][0]["worker"], "fuse_probe")
            self.assertEqual(result["blockers"][0]["state"], "caller_timeout")
            self.assertEqual(result["blockers"][0]["children"], [children[0].pid])
            self.now += 16
            blocked = self.request("confirm_gaming")
            self.assertEqual((blocked["result"], blocked["reason"]), ("BLOCKED", "FUSE_CHILD_STILL_ACTIVE"))
            self.assertEqual(self.request("cancel")["result"], "CANCELLED")
            self.assertEqual(self.request("prepare_gaming", OTHER, source="USB", resources=[])["result"], "DRAINING")
            os.kill(children[0].pid, 9)
            children[0].wait(timeout=3)
            self.assertEqual(self.request("status", OTHER)["result"], "READY")

    def test_admitted_parent_cannot_launch_new_probe_during_prepare(self):
        with quiesce.service(self.root), quiesce.operation(self.root, worker="library"):
            self.assertEqual(self.request("prepare_gaming", source="LOCAL", resources=[])["result"], "DRAINING")
            with patch.object(fuse_probe, "_spawn") as spawn:
                self.assertIsNone(fuse_probe.run({"action": "list", "path": "/unused"}, .1,
                                                 self.root, online=lambda: True))
                spawn.assert_not_called()

    def test_controller_exit_and_new_boot(self):
        script = """
import os, sys
from pathlib import Path
from lib import gaming
root, boot = [Path(path) for path in sys.argv[1:]]
data = {"version":1,"boot_id":boot.read_text(),"session_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}
assert gaming.command(dict(data, operation="prepare_gaming", source="LOCAL", resources=[]), root, boot)["result"] == "READY"
assert gaming.command(dict(data, operation="confirm_gaming"), root, boot, clock=lambda: 100, instance=lambda: "a" * 32)["result"] == "CONFIRMED"
os._exit(71)
"""
        with quiesce.service(self.root):
            result = subprocess.run([sys.executable, "-c", script, str(self.root), str(self.boot)], timeout=5)
        self.assertEqual(result.returncode, 71)
        self.assertEqual(self.request("status")["result"], "CONFIRMED")
        self.assertEqual(self.request("reconcile")["reason"], "RECOVERY_UNVERIFIED")
        with self.assertRaises(BlockingIOError):
            with quiesce.operation(self.root):
                pass
        self.restored = NEXT_INVOCATION
        self.assertEqual(self.request("reconcile")["result"], "RELEASED")
        self.boot.write_text(OTHER)
        # A real reboot clears /run. Simulate it using a new root, never by
        # opening an active lease from the old boot.
        self.root = self.root.with_name("new-run")
        self.assertEqual(self.request("status")["reason"], "BOOT_MISMATCH")
        with quiesce.service(self.root):
            self.assertEqual(self.request("prepare_gaming", OTHER, OTHER, source="USB", resources=[])["result"], "READY")

    def test_crash_between_retirement_writes_does_not_restore_ready(self):
        with quiesce.service(self.root):
            self.assertEqual(self.request("prepare_gaming", source="USB", resources=[])["result"], "READY")
            quiesce.write_state(self.root, "retired-" + SESSION, {"result": "CANCELLED"})
            self.assertEqual(self.request("confirm_gaming")["reason"], "RETIREMENT_PENDING")
            with self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    pass
            self.assertEqual(self.request("cancel")["result"], "CANCELLED")

    def test_duplicate_json_rejected_at_authenticated_cli(self):
        stdin = type("Input", (), {"buffer": io.BytesIO(b'{"version":1,"version":1}')})()
        with patch.object(gaming.os, "geteuid", return_value=0), patch.object(gaming.sys, "stdin", stdin), \
                patch("builtins.print") as output:
            self.assertEqual(gaming.main(), 2)
            self.assertEqual(json.loads(output.call_args.args[0])["reason"], "INVALID_REQUEST_OR_STATE")


class LocalRecoveryProofTest(unittest.TestCase):
    def test_requires_real_kodi_and_empty_gaming_cgroups(self):
        kodi = {"LoadState": "loaded", "ActiveState": "active", "MainPID": "42",
                "ControlGroup": "/system.slice/kodi.service", "Job": "[0 /]", "InvocationID": FIRST_INVOCATION}
        game = {"LoadState": "not-found", "ActiveState": "inactive"}
        states = lambda: [kodi, game, game]
        def processes(groups):
            return {group: [(42, "kodi.sh"), (43, "kodi.bin")] if group == kodi["ControlGroup"] else [] for group in groups}
        self.assertEqual(gaming.recovery_safe(states, processes, lambda pid: "12"), FIRST_INVOCATION)

        def lingering(groups):
            report = processes(groups)
            report[groups[-1]].append((99, "runtime"))
            return report
        self.assertFalse(gaming.recovery_safe(states, lingering, lambda pid: "12"))
        self.assertFalse(gaming.recovery_safe(states, lambda groups: {group: [] for group in groups}, lambda pid: "12"))

        starts = iter(("12", "13"))
        self.assertIsNone(gaming.recovery_safe(states, processes, lambda pid: next(starts)))
        bad_group = {**game, "ControlGroup": "/unexpected.slice/runtime"}
        self.assertIsNone(gaming.recovery_safe(lambda: [kodi, bad_group, game], processes, lambda pid: "12"))

    def test_cgroup_parser_uses_systemd_hierarchy(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "44"
            path.mkdir()
            group = gaming.GROUPS[-1]
            (path / "exe").symlink_to("/usr/bin/runtime")
            (path / "cgroup").write_text(f"4:cpu:{group}\n2:name=systemd:/other.service\n")
            self.assertEqual(gaming._processes([group], Path(temp))[group], [])
            (path / "cgroup").write_text(f"0::{group}/nested\n")
            self.assertEqual(gaming._processes([group], Path(temp))[group], [(44, "runtime")])
