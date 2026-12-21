import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_early_boot_recovery as early
from lib import rclone_runtime_update as runtime


class RuntimeLayoutReceiptTests(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)

        self.root = base / "runtime"
        self.root.mkdir(mode=0o700)

        self.parent = base / "transaction"
        self.marker = base / "marker.json"

        self.marker.write_text(json.dumps({
            "schema": rollout.SCHEMA,
            "layout": rollout.LAYOUT,
            "candidate_id": rollout.CANDIDATE_ID,
            "state": "active",
        }))
        self.marker.chmod(0o600)

        self.write_flag("enable", "NG\n")
        self.write_flag("state", "active\n")

        for obj, name, value in (
            (runtime, "ROOT", self.root),
            (rollout, "STATE_PATH", str(self.marker)),
            (guard, "legacy_recovery_pending", lambda: False),
            (guard, "client_recovery_pending", lambda: False),
        ):
            context = patch.object(obj, name, value)
            context.start()
            self.addCleanup(context.stop)

    def write_flag(self, name, value):
        path = self.root / name
        path.write_text(value)
        path.chmod(0o600)

    def required(self, feature=True):
        return guard.recovery_required(
            parent=str(self.parent),
            state_path=str(self.marker),
            feature_allowed=feature
        )

    def test_committed_runtime_without_migration_journal(self):
        self.assertFalse(self.required())
        self.assertEqual(
            early.interrupted_state(
                str(self.parent), str(self.marker)
            ),
            "ACTIVE_NO_RECOVERY"
        )
        self.assertFalse(self.parent.exists())

    def test_runtime_state_missing_blocks(self):
        (self.root / "state").unlink()
        self.assertTrue(self.required())

    def test_runtime_enable_missing_blocks(self):
        (self.root / "enable").unlink()
        self.assertTrue(self.required())

    def test_incomplete_migration_has_priority(self):
        target = self.parent / rollout.CANDIDATE_ID
        target.mkdir(parents=True, mode=0o700)
        self.assertTrue(self.required())

    def test_disabled_feature_blocks(self):
        self.assertTrue(self.required(False))

    def test_unsafe_marker_blocks(self):
        self.marker.chmod(0o666)
        self.assertTrue(self.required())

    def test_runtime_rollback_retains_committed_layout(self):
        for phase in ("switching", "restoring", "restored"):
            self.write_flag("state", phase + "\n")
            self.assertFalse(self.required())
