import ast
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from lib import frontend_policy, shared_log, storage_retry

ADDON = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class EfficiencyTests(unittest.TestCase):
    def retry(self, code, staging=False):
        source = ast.parse((ADDON / "service.py").read_text())
        fn = next(node for node in source.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_retry_storage_startup")
        commit = Mock()
        fenced = Mock()
        scope = {"storage_retry": storage_retry, "_storage_startup": storage_retry.Retry(),
                 "constants": SimpleNamespace(RCLONE_TWO_MOUNT_STAGING_ENABLED=staging),
                 "prepare_cloud_storage": Mock(return_value=(storage_retry.Result(code), None)),
                 "storage_observation": Mock(), "quiesce": Mock(), "_phase1_cloud_storage_blocking": commit,
                 "_serialized_storage_worker": fenced}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "service.py", "exec"), scope)
        scope[fn.name](Mock(abortRequested=Mock(return_value=False)), observed_route=True)
        return fenced, scope["_storage_startup"]

    def test_read_only_storage_observation_does_not_take_writer(self):
        for code in ("EXTERNAL_ACTIVE", "PRESERVED_LIVE"):
            fence, retry = self.retry(code)
            fence.assert_not_called()
            self.assertFalse(retry.pending)

    def test_staging_retains_writer_and_unverified_result_stays_pending(self):
        fence, _ = self.retry("EXTERNAL_ACTIVE", staging=True)
        fence.assert_called_once()
        fence, retry = self.retry("EXTERNAL_MOUNTS_PENDING")
        fence.assert_not_called()
        self.assertTrue(retry.pending)

    def test_disabled_workers_are_not_created(self):
        self.assertEqual(frontend_policy.optional_workers(SimpleNamespace()), ())
        config = SimpleNamespace(RCLONE_TOKEN_SYNC_ENABLED=True,
            RCLONE_LEGACY_RECOVERY_AUTO_ENABLED=True,
            RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED=False)
        self.assertEqual(frontend_policy.optional_workers(config), ("legacy_recovery", "token_sync"))

    def test_shared_log_rotation_and_disabled_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)
            path = profile / "service.log"
            shared_log.append(path, "first", limit=12)
            shared_log.append(path, "second", limit=12)
            self.assertEqual(path.read_text(), "second\n")
            self.assertEqual((profile / "service.log.1").read_text(), "first\n")
            log = shared_log.BackendLog(profile, emit=Mock())
            log.state("slot", "slot ready")
            log.state("slot", "slot ready")
            self.assertEqual(path.read_text().count("slot ready"), 1)
            (profile / "settings.xml").write_text('<settings><setting id="activar_log">false</setting></settings>')
            original = path.read_bytes()
            log("disabled")
            self.assertEqual(path.read_bytes(), original)
            log.emit.assert_called()

    def test_shared_log_refuses_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.write_bytes(b"untouched")
            path = root / "service.log"
            path.symlink_to(target)
            with self.assertRaises(OSError):
                shared_log.append(path, "no")
            self.assertEqual(target.read_bytes(), b"untouched")


if __name__ == "__main__":
    unittest.main()
