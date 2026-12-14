from contextlib import nullcontext
import importlib.util
import subprocess
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import lib

from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_boot_guard as guard


class TransferFenceTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.parent = str(self.root / "writer-fence")

        source = (
            Path(__file__).resolve().parents[1]
            / "service.cloud.masqelec/lib/rclone_utils.py"
        )

        spec = importlib.util.spec_from_file_location(
            "isolated_transfer_utils", source
        )

        self.rt = importlib.util.module_from_spec(spec)

        with patch.object(
            lib, "log_utils", Mock(), create=True
        ):
            spec.loader.exec_module(self.rt)

        for patcher in (
            patch.object(fence.quiesce, "operation", side_effect=nullcontext),
            patch.object(fence, "FENCE_PARENT", self.parent),
            patch.object(
                fence, "normalization_pending",
                return_value=False
            ),
            patch.object(
                guard, "recovery_required",
                return_value=False
            ),
            patch.object(
                self.rt, "which_rclone",
                return_value="/synthetic/rclone"
            ),
            patch.object(
                self.rt, "_maybe_wrap_ionice_nice",
                side_effect=lambda command: command
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def verify_held(self):
        with self.assertRaises(BlockingIOError):
            with fence.hold(self.parent):
                self.fail("Transfer without common fence")

    def calls(self):
        return (
            lambda: self.rt.stat_remote("drive", "file"),
            lambda: self.rt.copy_selected_remote_files_with_progress(
                "drive", "folder", ["file"], str(self.root)
            ),
            lambda: self.rt.sync_remote_dir(
                "drive", "folder", str(self.root)
            ),
            lambda: self.rt.copy_remote_to_tmp_then_move(
                "drive", "file", str(self.root)
            ),
            lambda: self.rt.copy_to_tmp_then_move_remote(
                "synthetic-file", "drive", "file"
            ),
        )

    def test_all_entries_defer_when_busy(self):
        with fence.hold(self.parent):
            with patch.object(
                self.rt.subprocess, "run"
            ) as run, patch.object(
                self.rt.subprocess, "Popen"
            ) as popen:

                results = [call() for call in self.calls()]

        self.assertIsNone(results[0]["exists"])

        self.assertEqual(
            results[0]["error"], "DEFERRED_WRITER_BUSY"
        )

        self.assertEqual(results[1:], [False] * 4)

        run.assert_not_called()
        popen.assert_not_called()

    def test_pending_recovery_blocks_transfer(self):
        guard.recovery_required.return_value = True

        with patch.object(
            self.rt.subprocess, "run"
        ) as run:

            result = self.rt.stat_remote("drive", "file")

        self.assertEqual(
            result["error"], "BLOCKED_STORAGE_RECOVERY"
        )

        run.assert_not_called()

    def fake_stat(self, *args, **kwargs):
        self.verify_held()

        return SimpleNamespace(
            returncode=0,
            stdout=b'[{"Name":"file","Size":3}]',
            stderr=b""
        )

    def test_public_stat_holds_fence(self):
        with patch.object(
            self.rt.subprocess, "run",
            side_effect=self.fake_stat
        ):
            self.assertEqual(
                self.rt.stat_remote("drive", "file"),
                {"exists": True, "size": 3}
            )

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_upload_and_verification_share_fence(self):
        source = self.root / "source"
        stage = self.root / "stage"

        source.write_bytes(b"abc")
        stage.mkdir()

        commands = []

        def run(command, **kwargs):
            self.verify_held()
            commands.append(command[1])

            if command[1] == "lsjson":
                return self.fake_stat()

            return SimpleNamespace(
                returncode=0,
                stdout=b"",
                stderr=b""
            )

        with patch.object(
            self.rt, "_select_tmp_dir",
            return_value=str(stage)
        ), patch.object(
            self.rt.subprocess, "run",
            side_effect=run
        ):

            self.assertTrue(
                self.rt.copy_to_tmp_then_move_remote(
                    str(source),
                    "drive",
                    "file"
                )
            )

        self.assertEqual(commands, ["copyto", "lsjson"])
        self.assertEqual(source.read_bytes(), b"abc")

    def test_exception_releases_transfer_fence(self):
        with patch.object(
            self.rt, "_stat_remote",
            side_effect=RuntimeError("synthetic")
        ):
            with self.assertRaises(RuntimeError):
                self.rt.stat_remote("drive", "file")

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def selected(self, **kwargs):
        return self.rt.copy_selected_remote_files_with_progress(
            "drive",
            "folder",
            ["myvideos/file"],
            str(self.root / "downloads"),
            **kwargs
        )

    def test_selected_copy_callback_failure_cleans_process(self):
        proc = Mock()
        proc.poll.return_value = None

        def terminate(process, **kwargs):
            self.verify_held()
            self.assertIs(process, proc)
            proc.poll.return_value = -15

        with patch.object(
            self.rt, "_stat_remote",
            return_value={"exists": True, "size": 3}
        ), patch.object(
            self.rt.subprocess, "Popen",
            return_value=proc
        ), patch.object(
            self.rt, "_terminate_proc_tree",
            side_effect=terminate
        ) as cleanup:

            with self.assertRaises(RuntimeError):
                self.selected(
                    on_progress_per_file=Mock(
                        side_effect=RuntimeError("synthetic")
                    )
                )

        cleanup.assert_called_once()

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_selected_copy_timeout_cleans_process(self):
        proc = Mock()
        proc.poll.return_value = None

        def terminate(process, **kwargs):
            self.verify_held()
            proc.poll.return_value = -15

        with patch.object(
            self.rt, "RCLONE_RETRIES", 1
        ), patch.object(
            self.rt, "_stat_remote",
            return_value={"exists": True, "size": 3}
        ), patch.object(
            self.rt.subprocess, "Popen",
            return_value=proc
        ), patch.object(
            self.rt.time, "monotonic",
            side_effect=[0, self.rt.RCLONE_TIMEOUT + 1]
        ), patch.object(
            self.rt.time, "sleep"
        ), patch.object(
            self.rt, "_terminate_proc_tree",
            side_effect=terminate
        ) as cleanup:

            self.assertFalse(self.selected())

        cleanup.assert_called_once()

    def test_selected_copy_uses_outer_fence_for_stat(self):

        def launch(command, **kwargs):
            self.verify_held()

            target = Path(command[3])
            target.write_bytes(b"abc")

            proc = Mock()
            proc.poll.return_value = 0

            return proc

        with patch.object(
            self.rt.subprocess, "run",
            side_effect=self.fake_stat
        ) as stat, patch.object(
            self.rt.subprocess, "Popen",
            side_effect=launch
        ) as copy:

            self.assertTrue(self.selected())

        stat.assert_called_once()
        copy.assert_called_once()

        self.assertEqual(
            (
                self.root / "downloads/myvideos/file"
            ).read_bytes(),
            b"abc"
        )

    def test_sigkill_is_followed_by_wait(self):
        proc = Mock()
        proc.poll.return_value = None

        proc.wait.side_effect = [
            subprocess.TimeoutExpired("synthetic", 5),
            0
        ]

        with patch.object(
            self.rt.os, "getpgid",
            side_effect=OSError("synthetic")
        ):
            self.rt._terminate_proc_tree(proc)

        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()

        self.assertEqual(proc.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
