import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import rclone_two_mount_native_writers as native
from test_rclone_mount_isolation import sample_units


class NativeWriterTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.expected = native.expected_commands(sample_units())

        self.unit = native.LEGACY[0]
        self.pid = 123

        self.states = {
            unit: {
                "LoadState": "loaded",
                "ActiveState": "inactive",
                "SubState": "dead",
                "MainPID": "0",
                "ControlPID": "0",
                "ControlGroup": "",
                "NeedDaemonReload": "no",
            }
            for unit in native.LEGACY
        }

    def process(self, pid, args, *,
                group=None, executable=None,
                comm="rclone", generation=100):

        path = self.root / str(pid)
        path.mkdir()

        group = group or (
            "/system.slice/" + self.unit
        )

        (path / "comm").write_text(comm + "\n")

        (path / "cmdline").write_bytes(
            bytes([0]).join(
                arg.encode() for arg in args
            ) + bytes([0])
        )

        os.symlink(
            executable or args[0],
            path / "exe"
        )

        (path / "cgroup").write_text(
            "0::" + group + "\n"
        )

        fields = ["S"] + ["0"] * 18 + [str(generation)]

        (path / "stat").write_text(
            str(pid) + " (rclone) " + " ".join(fields)
        )

        return path

    def activate(self):

        self.states[self.unit].update({
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": str(self.pid),
            "ControlGroup":
                "/system.slice/" + self.unit,
        })

        return self.process(
            self.pid, self.expected[self.unit]
        )

    def verify(self, allowed=()):

        return native.verify(
            self.expected,
            allowed,
            proc_root=str(self.root),
            status=lambda name: dict(self.states[name])
        )

    def test_no_writers(self):
        self.assertTrue(self.verify())

    def test_authorized_legacy_writer(self):
        self.activate()
        self.assertTrue(self.verify((self.unit,)))

    def test_running_writer_denied_when_frozen(self):
        self.activate()
        self.assertFalse(self.verify())

    def test_unmanaged_rclone_denied(self):
        self.process(
            999,
            ("/usr/bin/rclone", "ls", "synthetic:")
        )

        self.assertFalse(self.verify())

    def test_extra_writer_denied(self):
        self.activate()

        self.process(
            999,
            self.expected[self.unit]
        )

        self.assertFalse(self.verify((self.unit,)))

    def test_wrong_cgroup_denied(self):

        path = self.activate()

        (path / "cgroup").write_text(
            "0::/system.slice/foreign.service\n"
        )

        self.assertFalse(self.verify((self.unit,)))

    def test_wrong_config_denied(self):

        path = self.activate()

        args = list(self.expected[self.unit])

        index = args.index("--config") + 1

        args[index] = "/tmp/foreign.conf"

        (path / "cmdline").write_bytes(
            bytes([0]).join(
                arg.encode() for arg in args
            ) + bytes([0])
        )

        self.assertFalse(self.verify((self.unit,)))

    def test_wrong_executable_denied(self):

        path = self.activate()

        (path / "exe").unlink()

        os.symlink(
            "/tmp/foreign-rclone",
            path / "exe"
        )

        self.assertFalse(self.verify((self.unit,)))

    def test_unit_reload_required_denied(self):

        self.activate()

        self.states[self.unit]["NeedDaemonReload"] = "yes"

        self.assertFalse(self.verify((self.unit,)))

    def test_missing_process_denied(self):

        self.states[self.unit].update({
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": str(self.pid),
            "ControlGroup":
                "/system.slice/" + self.unit,
        })

        self.assertFalse(self.verify((self.unit,)))

    def test_incomplete_process_inventory_denied(self):

        path = self.activate()

        (path / "stat").unlink()

        self.assertFalse(self.verify((self.unit,)))

    def test_process_identity_changes_denied(self):

        self.activate()

        with patch.object(
            native,
            "_generation",
            side_effect=[100, 101]
        ):

            self.assertFalse(self.verify((self.unit,)))

    def test_recovery_commands_use_private_config(self):

        path = (
            "/storage/test/"
            "canonical-recovery-candidate.conf"
        )

        commands = native.expected_commands(
            sample_units(),
            recovery_path=path
        )

        for args in commands.values():

            self.assertEqual(
                args[args.index("--config") + 1],
                path
            )

    def test_no_systemd_calls_in_inventory(self):

        self.activate()

        with patch.object(
            native.subprocess, "run",
            side_effect=AssertionError("Unexpected systemctl")
        ) as run:

            self.assertTrue(
                self.verify((self.unit,))
            )

        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
