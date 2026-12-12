import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from lib import rclone_two_mount_native_writers as native
from lib import rclone_two_mount_normalization_runtime as runtime

from test_rclone_mount_isolation import sample_units
import test_rclone_two_mount_native_writers as fixtures


class EffectiveTests(unittest.TestCase):

    def setUp(self):

        self.expected = native.expected_commands(
            sample_units()
        )

        self.unit = native.LEGACY[0]
        self.args = self.expected[self.unit]

    @staticmethod
    def effective(args):

        return (
            "{ path=" + args[0]
            + " ; argv[]=" + " ".join(args)
            + " ; ignore_errors=no ; pid=0 }"
        )

    def test_exact_effective_command(self):

        self.assertTrue(
            native.matches_execstart(
                self.effective(self.args),
                self.args
            )
        )

    def test_changed_effective_command(self):

        args = list(self.args)
        args[-1] = "99M"

        self.assertFalse(
            native.matches_execstart(
                self.effective(args),
                self.args
            )
        )

    def test_multiple_execstart_rejected(self):

        raw = self.effective(self.args)

        self.assertFalse(
            native.matches_execstart(
                raw + " " + raw,
                self.args
            )
        )

    def test_ignore_errors_rejected(self):

        self.assertFalse(
            native.matches_execstart(
                self.effective(self.args).replace(
                    "ignore_errors=no",
                    "ignore_errors=yes"
                ),
                self.args
            )
        )

    def test_effective_layout_verified(self):

        status = lambda unit: {
            "LoadState": "loaded",
            "NeedDaemonReload": "no",
            "ControlPID": "0",
        }

        self.assertTrue(
            native.verify_effective(
                self.expected,
                read=lambda unit: self.effective(
                    self.expected[unit]
                ),
                status=status
            )
        )

    def test_reload_required_blocks_effective_layout(self):

        read = Mock()

        self.assertFalse(
            native.verify_effective(
                self.expected,
                read=read,
                status=lambda unit: {
                    "LoadState": "loaded",
                    "NeedDaemonReload": "yes",
                    "ControlPID": "0",
                }
            )
        )

        read.assert_not_called()


class NativeIntegrationTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.folder = Path(temp.name)

        for name, data in sample_units().items():

            path = self.folder / name
            path.write_bytes(data)
            path.chmod(0o600)

        self.layout = Mock(return_value=True)

        self.checks = runtime.NativeChecks(
            self.folder,
            self.layout
        )

    def test_claimed_uses_recovery_commands(self):

        with patch.object(
            self.checks, "phase",
            return_value="claimed"
        ), patch.object(
            native, "verify", return_value=True
        ) as verify:

            self.assertTrue(
                self.checks.writers_allowed(native.LEGACY)
            )

        commands = verify.call_args.args[0]

        for args in commands.values():

            self.assertEqual(
                args[args.index("--config") + 1],
                str(
                    self.folder /
                    "canonical-recovery-candidate.conf"
                )
            )

    def test_authorized_start_uses_canonical_commands(self):

        with patch.object(
            self.checks, "phase",
            return_value="start_authorized"
        ), patch.object(
            native, "verify", return_value=True
        ) as verify:

            self.assertTrue(
                self.checks.writers_allowed(native.LEGACY)
            )

        self.assertEqual(
            verify.call_args.args[0],
            native.expected_commands(sample_units())
        )

    def test_layout_blocked_before_start_authorization(self):

        with patch.object(
            self.checks, "phase",
            return_value="canonical_ready"
        ), patch.object(
            native, "verify_effective"
        ) as effective:

            self.assertFalse(
                self.checks.layout_verified()
            )

        effective.assert_not_called()
        self.layout.assert_not_called()

    def test_layout_requires_native_and_extra_verification(self):

        with patch.object(
            self.checks, "phase",
            return_value="start_authorized"
        ), patch.object(
            native, "verify_effective",
            return_value=False
        ) as effective:

            self.assertFalse(
                self.checks.layout_verified()
            )

            self.layout.assert_not_called()

            effective.return_value = True

            self.assertTrue(
                self.checks.layout_verified()
            )

            self.layout.return_value = False

            self.assertFalse(
                self.checks.layout_verified()
            )

    def test_entry_requires_explicit_authorization(self):

        with patch.object(
            runtime, "execute_fenced"
        ) as execute:

            self.assertEqual(
                runtime.execute_native_fenced(
                    "parent", "config", "units", "state"
                ),
                "BLOCKED_NOT_AUTHORIZED"
            )

        execute.assert_not_called()

    def test_entry_denies_external_writer_override(self):

        with patch.object(
            runtime, "execute_fenced"
        ) as execute:

            self.assertEqual(
                runtime.execute_native_fenced(
                    "parent", "config", "units", "state",
                    authorized=True,
                    layout_verified=lambda: True,
                    writers_allowed=lambda allowed: True
                ),
                "BLOCKED_EXTERNAL_GUARD_OVERRIDE"
            )

        execute.assert_not_called()

    def test_entry_supplies_native_callbacks(self):

        with patch.object(
            runtime, "execute_fenced",
            return_value="SYNTHETIC"
        ) as execute:

            result = runtime.execute_native_fenced(
                str(self.folder),
                "config", "units", "state",
                authorized=True,
                layout_verified=self.layout
            )

        self.assertEqual(result, "SYNTHETIC")

        options = execute.call_args.kwargs

        self.assertTrue(
            callable(options["writers_allowed"])
        )

        self.assertTrue(
            callable(options["layout_verified"])
        )

        self.assertTrue(callable(options["invoke"]))


class ReloadCompatibilityTests(unittest.TestCase):

    def test_stopped_unit_pending_reload(self):

        fixture = fixtures.NativeWriterTests("test_no_writers")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        fixture.states[fixture.unit][
            "NeedDaemonReload"
        ] = "yes"

        self.assertTrue(fixture.verify())


if __name__ == "__main__":
    unittest.main()
