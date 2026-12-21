"""Physical mountinfo regression: only stale owned binds are repaired."""
from contextlib import nullcontext
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

from lib import rclone_runtime_update as runtime
from lib import fuse_probe
from lib import rclone_two_mount_plan as plan
from lib import rclone_two_mount_rollout as rollout

def inventory(stale=(0, 2), foreign=False, stacked=False):
    lines = []
    for i, root in enumerate(plan.FUSE_ROOTS):
        lines.append(f"{10+i} 1 0:{40+i} / {root} ro - fuse.rclone {plan.ACCOUNT_REMOTES[i]}: ro")
    for pos, (_, i, folder, dst) in enumerate(plan.BIND_MAP):
        suffix = "//deleted" if pos in stale else ""
        dev = 99 if foreign and pos == 0 else 40+i
        line = f"{20+pos} 1 0:{dev} /{folder}{suffix} {dst} ro - fuse.rclone {plan.ACCOUNT_REMOTES[i]}: ro"
        lines.append(line)
        if stacked and pos == 0:
            lines.append(line)
    return "\n".join(lines)

class DeletedBindTests(unittest.TestCase):
    def test_exact_deleted_only(self):
        items = runtime._deleted_bind_plan(inventory())
        self.assertEqual(items, (plan.BIND_MAP[0], plan.BIND_MAP[2]))
        self.assertEqual(runtime._deleted_bind_plan(inventory(stale=())), ())
        self.assertEqual(runtime._deleted_bind_plan(inventory(foreign=True)), ())
        self.assertEqual(runtime._deleted_bind_plan(inventory(stacked=True)), ())
        self.assertEqual(runtime._deleted_bind_plan(inventory().replace("/tvshows//deleted", "/other")), ())
        self.assertEqual(runtime._deleted_bind_plan(inventory().replace(" ro -", " rw -", 1)), ())

    def test_source_unreadable_never_stops_mount(self):
        with patch.object(runtime.view, "read_mountinfo", return_value=inventory()), \
             patch.object(runtime, "systemctl", return_value=b"active") as ctl, \
             patch.object(runtime, "_media_processes_match", return_value=True), \
             patch.object(runtime, "_managed_bind", return_value=True), \
             patch.object(fuse_probe, "run", return_value=None):
            self.assertEqual(runtime._repair_deleted_binds(Path("/fixture/rclone"), lambda: True),
                             "DEFERRED_MEDIA_BIND_SOURCE")
            self.assertTrue(all(call.args[0] == "show" for call in ctl.call_args_list))

    def test_repair_only_two_binds_and_no_root_restart(self):
        lines = inventory().splitlines()
        actions = []
        def read():
            return "\n".join(lines)
        def ctl(action, *args, **kwargs):
            if action == "show":
                return b"active"
            unit = args[0]
            actions.append((action, unit))
            row = next(item for item in plan.BIND_MAP if item[0] == unit)
            idx, folder, target = row[1:]
            if action == "stop":
                lines[:] = [line for line in lines if line.split()[4] != target]
            elif action == "start":
                lines.append(f"90 1 0:{40+idx} /{folder} {target} ro - fuse.rclone {plan.ACCOUNT_REMOTES[idx]}: ro")
            else:
                raise AssertionError(action)
        with patch.object(runtime.view, "read_mountinfo", side_effect=read), \
             patch.object(runtime, "systemctl", side_effect=ctl), \
             patch.object(runtime, "_media_processes_match", return_value=True), \
             patch.object(runtime, "_managed_bind", return_value=True), \
             patch.object(runtime, "media_healthy", return_value=True), \
             patch.object(runtime.quiesce, "phase", return_value=nullcontext()), \
             patch.object(fuse_probe, "run", return_value=False) as probe:
            self.assertEqual(runtime._repair_deleted_binds(Path("/fixture/rclone"), lambda: True),
                             "RECOVERED_MEDIA_BINDS")
        self.assertEqual(actions, [(action, plan.BIND_MAP[i][0]) for i in (0, 2)
                                   for action in ("stop", "start")])
        self.assertEqual(probe.call_args.args[0]["roots"],
                         [plan.FUSE_ROOTS[0]+"/tvshows", plan.FUSE_ROOTS[0]+"/movies"])

    def test_activity_or_unmanaged_bind_prevents_changes(self):
        for managed, idle, wanted in ((False, True, "BLOCKED_MEDIA_BIND_REPAIR"),
                                      (True, False, "DEFERRED_ACTIVITY")):
            with patch.object(runtime.view, "read_mountinfo", return_value=inventory()), \
                 patch.object(runtime, "systemctl", return_value=b"active") as ctl, \
                 patch.object(runtime, "_media_processes_match", return_value=True), \
                 patch.object(runtime, "_managed_bind", return_value=managed), \
                 patch.object(fuse_probe, "run") as probe:
                self.assertEqual(runtime._repair_deleted_binds(Path("/fixture/rclone"), lambda: idle), wanted)
                self.assertTrue(all(call.args[0] == "show" for call in ctl.call_args_list))
                probe.assert_not_called()

    def test_foreign_or_missing_never_calls_systemd(self):
        for text in (inventory(foreign=True), inventory(stacked=True), inventory(stale=())):
            with patch.object(runtime.view, "read_mountinfo", return_value=text), \
                 patch.object(runtime, "systemctl") as ctl:
                self.assertIsNone(runtime._repair_deleted_binds(Path("/fixture/rclone"), lambda: True))
                ctl.assert_not_called()
