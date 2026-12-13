import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch, Mock

from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_native_writers as native
from lib import rclone_two_mount_normalization_recovery as normalization


class LegacyFenceTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.parent = self.root / "legacy"

        self.current = self.parent / "current"

        self.writer = self.root / "writer"

        self.operation = Mock()

        self.enterContext(
            patch.object(
                guard,
                "LEGACY_TXN_PARENT",
                str(self.parent)
            )
        )

    def create_pending(self):

        self.parent.mkdir(mode=0o700)

        self.current.mkdir(mode=0o700)

    def test_absent_transaction(self):

        self.assertFalse(
            guard.legacy_recovery_pending()
        )

    def test_empty_private_parent(self):

        self.parent.mkdir(mode=0o700)

        self.assertFalse(
            guard.legacy_recovery_pending()
        )

    def test_current_directory_blocks(self):

        self.create_pending()

        self.assertTrue(
            guard.legacy_recovery_pending()
        )

    def test_invalid_current_blocks(self):

        self.parent.mkdir(mode=0o700)

        self.current.write_text("invalid")

        self.assertTrue(
            guard.legacy_recovery_pending()
        )

    def test_current_symlink_blocks(self):

        self.parent.mkdir(mode=0o700)

        self.current.symlink_to(
            self.root / "nonexistent"
        )

        self.assertTrue(
            guard.legacy_recovery_pending()
        )

    def test_unsafe_parent_blocks(self):

        self.parent.mkdir(mode=0o755)
        self.parent.chmod(0o755)

        self.assertTrue(
            guard.legacy_recovery_pending()
        )

    def test_archived_transaction_not_pending(self):

        self.create_pending()

        self.current.rename(
            self.parent / "verified-archive"
        )

        self.assertFalse(
            guard.legacy_recovery_pending()
        )

    def test_boot_guard_blocks_pending_legacy(self):

        self.create_pending()

        self.assertTrue(
            guard.recovery_required(
                parent=str(self.root / "migration"),
                state_path=str(self.root / "state"),
                feature_allowed=True
            )
        )

    def test_ordinary_writer_blocked(self):

        self.create_pending()

        result = fence.run_serialized(
            self.operation,
            parent=str(self.writer),
            txn_parent=str(self.root / "migration")
        )

        self.assertEqual(
            result,
            "BLOCKED_LEGACY_RECOVERY"
        )

        self.operation.assert_not_called()

    def test_v2_recovery_worker_blocked(self):

        self.create_pending()

        result = fence.run_serialized(
            self.operation,
            recovery=True,
            feature_allowed=True,
            parent=str(self.writer),
            txn_parent=str(self.root / "migration")
        )

        self.assertEqual(
            result,
            "BLOCKED_LEGACY_RECOVERY"
        )

        self.operation.assert_not_called()

    def test_normalization_blocked_before_mutation(self):

        self.create_pending()

        with patch.object(
            normalization, "classify"
        ) as classify:

            result = normalization.tick(
                str(self.root / "migration"),
                str(self.root / "canonical.conf"),
                str(self.root / "units"),
                str(self.root / "state"),
                authorized=True,
                fence_parent=str(self.writer)
            )

        self.assertEqual(
            result,
            "BLOCKED_LEGACY_RECOVERY"
        )

        classify.assert_not_called()

    def test_common_fence_released_after_block(self):

        self.create_pending()

        fence.run_serialized(
            self.operation,
            parent=str(self.writer)
        )

        with fence.hold(str(self.writer)) as lease:

            self.assertTrue(lease.owned())


class NativeInventoryTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.expected = {
            name: (
                "/usr/bin/rclone",
                "mount",
                "synthetic:media",
                "/synthetic/mount"
            )
            for name in native.LEGACY
        }

    def process(
        self, pid, comm, raw, executable
    ):

        directory = self.root / str(pid)

        directory.mkdir()

        fields = (
            ["S"] + ["0"] * 18 + ["12345"]
        )

        (directory / "stat").write_text(
            f"{pid} ({comm}) "
            + " ".join(fields)
        )

        (directory / "comm").write_text(
            comm + "\n"
        )

        (directory / "cmdline").write_bytes(raw)

        (directory / "exe").symlink_to(
            executable
        )

        (directory / "cgroup").write_text(
            "0::/system.slice/synthetic.service\n"
        )

    def test_unrelated_nonterminated_command(self):

        self.process(
            123,
            "avahi-daemon",
            b"avahi-daemon: running",
            "/usr/sbin/avahi-daemon"
        )

        self.assertEqual(
            native.inventory(
                self.expected, self.root
            ),
            {}
        )

    def test_unrelated_terminated_command(self):

        self.process(
            124,
            "unrelated",
            b"/bin/unrelated\x00",
            "/bin/unrelated"
        )

        self.assertEqual(
            native.inventory(
                self.expected, self.root
            ),
            {}
        )

    def test_recognized_rclone_requires_complete_command(self):

        self.process(
            125,
            "rclone",
            b"/usr/bin/rclone",
            "/usr/bin/rclone"
        )

        with self.assertRaises(
            (ValueError, OSError)
        ):

            native.inventory(
                self.expected, self.root
            )

    def test_unknown_rclone_arguments_block(self):

        self.process(
            126,
            "rclone",
            b"",
            "/usr/bin/rclone"
        )

        with self.assertRaises(
            (ValueError, OSError)
        ):

            native.inventory(
                self.expected, self.root
            )

    def test_recognized_complete_process(self):

        args = next(
            iter(self.expected.values())
        )

        self.process(
            127,
            "rclone",
            b"\x00".join(
                arg.encode() for arg in args
            ) + b"\x00",
            args[0]
        )

        observed = native.inventory(
            self.expected, self.root
        )

        self.assertEqual(set(observed), {127})

        self.assertEqual(
            observed[127][2], args
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
