import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import rclone_two_mount_normalization_runtime as rt
from lib import rclone_two_mount_normalization as norm
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_recovery_units as recovery
from lib import rclone_two_mount_legacy_finalize as finalize
from lib import rclone_two_mount_normalization_systemd as sd

from test_rclone_mount_isolation import sample_units
from test_rclone_two_mount_normalization_systemd import FakeSystemd


class PowerLoss(BaseException):
    pass


def config(one="original", google="local"):
    rows = []

    for name, kind, value in (
        ("one1", "onedrive", one),
        ("one2", "onedrive", one),
        ("google1", "drive", google),
        ("google2", "drive", google),
    ):
        rows.extend([
            "[" + name + "]",
            "type = " + kind
        ])

        if kind == "onedrive":
            rows.extend([
                "drive_id = " + name,
                "drive_type = personal"
            ])

        rows.extend([
            "token = " + json.dumps({
                "refresh_token": value + "-" + name,
                "access_token": "synthetic"
            }),
            ""
        ])

    return "\n".join(rows).encode()


class RuntimeTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)
        self.parent = self.root / "transactions"
        self.units = self.root / "units"
        self.tx = self.parent / rollout.CANDIDATE_ID
        self.state = self.root / "mode.json"
        self.canonical = self.root / "rclone.conf"

        for p in (self.parent, self.units, self.tx):
            p.mkdir(mode=0o700)

        self.before = config()
        self.recovered = config("recovered", "older")

        self.expected = finalize.merge_verified(
            self.before, self.recovered
        )

        self.recovery = self.tx / (
            "canonical-recovery-candidate.conf"
        )

        for path, content in (
            (self.canonical, self.before),
            (self.tx / "canonical.conf", self.before),
            (self.recovery, self.recovered),
            (
                self.tx / "phase.json",
                journal._state_bytes("legacy_restored")
            ),
        ):
            journal._write_new(str(path), content)

        self.saved = sample_units()

        self.overrides = recovery.overrides(
            self.saved, str(self.recovery)
        )

        for unit, content in self.saved.items():
            journal._write_new(
                str(self.tx / unit), content
            )

            path = self.units / unit
            path.write_bytes(content)
            path.chmod(0o644)

            folder = self.units / (unit + ".d")
            folder.mkdir(mode=0o700)

            path = folder / recovery.DROPIN
            path.write_bytes(self.overrides[unit])
            path.chmod(0o644)

        self.system = FakeSystemd()

        self.fence = True
        self.busy = False
        self.pending = False
        self.foreign_writer = False
        self.healthy = True

    def active_legacy(self):
        return {
            unit for unit in sd.LEGACY
            if self.system.states[unit]["ActiveState"]
            == "active"
        }

    def invoke(self, args):
        if args[1] == "start":
            self.assertEqual(
                norm.read_phase(str(self.tx)),
                "start_authorized"
            )

            self.assertTrue(self.layout_verified())

        return self.system.invoke(args)

    def layout_verified(self):
        return all(
            not (self.units / (u + ".d")).exists()
            and (self.units / u).read_bytes() == data
            for u, data in self.saved.items()
        )

    def execute(self, **overrides):
        args = {
            "authorized": True,
            "fence_owned": lambda: self.fence,
            "idle": lambda: not self.busy,
            "writers_allowed": lambda allowed: (
                not self.foreign_writer
                and self.active_legacy() <= set(allowed)
            ),
            "mounts_clear": lambda: (
                not self.active_legacy()
            ),
            "layout_verified": self.layout_verified,
            "live_health": lambda: (
                self.healthy
                and self.active_legacy() == set(sd.LEGACY)
            ),
            "client_pending": lambda: self.pending,
            "invoke": self.invoke
        }

        args.update(overrides)

        # Each call creates a new runtime adapter.
        return rt.execute(
            str(self.parent),
            str(self.canonical),
            str(self.units),
            str(self.state),
            **args
        )

    def phase(self):
        return norm.read_phase(str(self.tx))

    def verify_complete(self):
        self.assertEqual(self.phase(), "verified")
        self.assertTrue(self.layout_verified())
        self.assertEqual(
            self.canonical.read_bytes(), self.expected
        )
        self.assertEqual(
            self.active_legacy(), set(sd.LEGACY)
        )
        self.assertEqual(
            self.recovery.read_bytes(), self.recovered
        )

    def test_normal(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.verify_complete()

    def test_repeat_without_service_restart(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.system.events.clear()

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.assertEqual(self.system.events, [])

    def test_unauthorized(self):
        self.assertEqual(
            self.execute(authorized=False),
            "BLOCKED_NOT_AUTHORIZED"
        )

        self.assertIsNone(self.phase())
        self.assertEqual(self.system.events, [])

    def test_missing_writer_fence(self):
        self.fence = False

        self.assertEqual(
            self.execute(), "BLOCKED_WRITER_FENCE"
        )

        self.assertEqual(self.system.events, [])

    def test_missing_callback(self):
        self.assertEqual(
            self.execute(writers_allowed=None),
            "BLOCKED_MISSING_RUNTIME_GUARDS"
        )

        self.assertEqual(self.system.events, [])

    def test_busy_before_claim(self):
        self.busy = True

        self.assertEqual(
            self.execute(), "DEFERRED_ACTIVITY"
        )

        self.assertIsNone(self.phase())
        self.assertEqual(self.system.events, [])

    def test_competing_client_recovery(self):
        self.pending = True

        self.assertEqual(
            self.execute(), "BLOCKED_RUNTIME_CONFLICT"
        )

        self.assertEqual(self.system.events, [])

    def test_existing_mode_marker(self):
        self.state.write_text("synthetic")

        self.assertEqual(
            self.execute(), "BLOCKED_RUNTIME_CONFLICT"
        )

        self.assertEqual(self.system.events, [])

    def test_exclusive_journal_lock(self):
        with journal.locked(str(self.parent)):
            self.assertEqual(
                self.execute(),
                "BLOCKED_TRANSACTION_LOCK"
            )

        self.assertEqual(self.system.events, [])

    def test_foreign_override_preserved(self):
        extra = self.units / (
            sd.LEGACY[0] + ".d"
        ) / "foreign.conf"

        extra.write_text("synthetic")

        self.assertEqual(
            self.execute(), "BLOCKED_PREFLIGHT"
        )

        self.assertTrue(extra.exists())
        self.assertEqual(self.system.events, [])

    def test_changed_legacy_unit(self):
        path = self.units / sd.LEGACY[0]

        path.write_bytes(
            path.read_bytes() + b"\n# modified\n"
        )

        self.assertEqual(
            self.execute(), "BLOCKED_PREFLIGHT"
        )

        self.assertEqual(self.system.events, [])

    def test_foreign_writer_blocks_commit(self):
        self.foreign_writer = True

        self.assertEqual(
            self.execute(), "WRITERS_NOT_FROZEN"
        )

        self.assertEqual(
            self.canonical.read_bytes(), self.before
        )

        self.assertEqual(self.system.events, [])

        self.foreign_writer = False

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.verify_complete()

    def test_partial_freeze_resumes(self):
        self.system.failure = (
            "stop", sd.LEGACY[2]
        )

        self.assertEqual(
            self.execute(), "WRITERS_NOT_FROZEN"
        )

        self.assertEqual(self.phase(), "claimed")

        self.assertEqual(
            self.canonical.read_bytes(), self.before
        )

        self.system.failure = None

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.verify_complete()

    def test_partial_start_resumes(self):
        self.system.failure = (
            "start", sd.LEGACY[2]
        )

        self.assertEqual(
            self.execute(), "LEGACY_START_PENDING"
        )

        self.assertEqual(
            self.phase(), "start_authorized"
        )

        self.system.failure = None
        self.system.events.clear()

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        for unit in sd.LEGACY[:2]:
            self.assertNotIn(
                ("start", unit), self.system.events
            )
            self.assertNotIn(
                ("stop", unit), self.system.events
            )

        self.verify_complete()

    def test_health_pending_resumes(self):
        self.healthy = False

        self.assertEqual(
            self.execute(), "LEGACY_HEALTH_PENDING"
        )

        self.assertEqual(
            self.phase(), "start_authorized"
        )

        self.healthy = True
        self.system.events.clear()

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.assertFalse(any(
            op in ("start", "stop")
            for op, _ in self.system.events
        ))

        self.verify_complete()

    def interrupt_at(self, phase):
        store = norm._store

        def interrupted(folder, old, new):
            store(folder, old, new)

            if new == phase:
                raise PowerLoss(new)

        with patch.object(
            norm, "_store",
            side_effect=interrupted
        ):
            with self.assertRaises(PowerLoss):
                self.execute()

        self.assertEqual(self.phase(), phase)

    def test_resume_every_durable_phase(self):
        # Independent filesystem and systemd state per phase.
        for phase in norm.PHASES:
            with self.subTest(phase=phase):
                env = RuntimeTests()
                env.setUp()

                try:
                    env.interrupt_at(phase)

                    env.assertEqual(
                        env.execute(),
                        "READY_TO_ARCHIVE"
                    )

                    env.verify_complete()
                finally:
                    env.doCleanups()

    def test_changed_tokens_before_authorization(self):
        self.interrupt_at("canonical_ready")

        modified = config("unexpected", "local")

        journal._replace_private(
            str(self.canonical), modified
        )

        self.system.events.clear()

        self.assertEqual(
            self.execute(),
            "CANONICAL_COMMIT_UNVERIFIED"
        )

        self.assertEqual(
            self.canonical.read_bytes(), modified
        )

        self.assertEqual(self.system.events, [])

    def test_fence_lost_after_commit(self):
        self.interrupt_at("canonical_committed")

        self.fence = False
        self.system.events.clear()

        self.assertEqual(
            self.execute(), "BLOCKED_WRITER_FENCE"
        )

        self.assertEqual(self.system.events, [])

        self.fence = True

        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.verify_complete()

    def test_guard_keeps_verified_journal_pending(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        with patch.object(
            rt.guard,
            "client_recovery_pending",
            return_value=False
        ):
            self.assertTrue(
                rt.guard.recovery_required(
                    parent=str(self.parent),
                    state_path=str(self.state),
                    unit_dir=str(self.units),
                    feature_allowed=True
                )
            )

        self.assertTrue(self.tx.exists())


    def archives(self):
        return list(
            self.parent.glob("legacy-normalized-*")
        )

    def assert_archived(self):
        self.assertFalse(self.tx.exists())

        archives = self.archives()
        self.assertEqual(len(archives), 1)

        saved = archives[0]

        self.assertEqual(
            saved.stat().st_mode & 0o777, 0o700
        )

        self.assertEqual(
            journal.phase(str(saved)),
            "legacy_restored"
        )

        self.assertEqual(
            norm.read_phase(str(saved)),
            "verified"
        )

        self.assertEqual(
            (
                saved /
                "canonical-recovery-candidate.conf"
            ).read_bytes(),
            self.recovered
        )

        self.assertEqual(
            (
                saved /
                "normalization-files/before.conf"
            ).read_bytes(),
            self.before
        )

        self.assertEqual(
            (
                saved /
                "normalization-files/after.conf"
            ).read_bytes(),
            self.expected
        )

        for path in saved.rglob("*"):
            if path.is_file():
                self.assertEqual(
                    path.stat().st_mode & 0o777,
                    0o600
                )

        self.assertEqual(
            self.canonical.read_bytes(),
            self.expected
        )

        self.assertEqual(
            self.active_legacy(), set(sd.LEGACY)
        )

        self.assertTrue(self.layout_verified())

    def test_archive_preserves_private_journal(self):
        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        self.assert_archived()

        with patch.object(
            rt.guard,
            "client_recovery_pending",
            return_value=False
        ):
            self.assertFalse(
                rt.guard.recovery_required(
                    parent=str(self.parent),
                    state_path=str(self.state),
                    unit_dir=str(self.units),
                    feature_allowed=True
                )
            )

    def test_archive_is_idempotent(self):
        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        self.system.events.clear()

        self.assertEqual(
            self.execute(archive_verified=True),
            "NO_PENDING"
        )

        self.assertEqual(self.system.events, [])
        self.assert_archived()

    def test_archive_denied_with_pending_health(self):
        self.healthy = False

        self.assertEqual(
            self.execute(archive_verified=True),
            "LEGACY_HEALTH_PENDING"
        )

        self.assertTrue(self.tx.exists())
        self.assertEqual(self.archives(), [])

        self.healthy = True

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        self.assert_archived()

    def test_archive_rechecks_health(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        checks = iter((True, False))

        self.system.events.clear()

        self.assertEqual(
            self.execute(
                archive_verified=True,
                live_health=lambda: next(checks)
            ),
            "BLOCKED_ARCHIVE_HEALTH"
        )

        self.assertTrue(self.tx.exists())
        self.assertEqual(self.archives(), [])
        self.assertEqual(self.system.events, [])

    def test_archive_blocks_competing_recovery(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        self.pending = True
        self.system.events.clear()

        self.assertEqual(
            self.execute(archive_verified=True),
            "BLOCKED_RUNTIME_CONFLICT"
        )

        self.assertEqual(self.archives(), [])
        self.assertTrue(self.tx.exists())
        self.assertEqual(self.system.events, [])

    def test_archive_rename_failure_preserves_journal(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        with patch.object(
            rt.os, "rename",
            side_effect=OSError("synthetic")
        ):
            self.assertEqual(
                self.execute(archive_verified=True),
                "NORMALIZATION_RECOVERY_REQUIRED"
            )

        self.assertTrue(self.tx.exists())
        self.assertEqual(self.archives(), [])

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        self.assert_archived()

    def test_archive_interruption_after_rename(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        rename = rt.os.rename

        def interrupted(src, dst):
            rename(src, dst)
            raise PowerLoss("archive")

        with patch.object(
            rt.os, "rename",
            side_effect=interrupted
        ):
            with self.assertRaises(PowerLoss):
                self.execute(archive_verified=True)

        self.system.events.clear()

        self.assertEqual(
            self.execute(archive_verified=True),
            "NO_PENDING"
        )

        self.assert_archived()
        self.assertEqual(self.system.events, [])

    def test_archive_parent_sync_failure_can_resume(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        sync = journal._sync

        def interrupted(path):
            if (
                Path(path) == self.parent
                and self.archives()
                and not self.tx.exists()
            ):
                raise OSError("synthetic sync failure")

            sync(path)

        with patch.object(
            journal, "_sync",
            side_effect=interrupted
        ):
            self.assertEqual(
                self.execute(archive_verified=True),
                "NORMALIZATION_RECOVERY_REQUIRED"
            )

        self.assertEqual(
            self.execute(archive_verified=True),
            "NO_PENDING"
        )

        self.assert_archived()


    def archive_receipt(self):
        return self.parent / rt.guard.ARCHIVE_PENDING

    def archive_guard_blocked(self):
        with patch.object(
            rt.guard,
            "client_recovery_pending",
            return_value=False
        ):
            return rt.guard.recovery_required(
                parent=str(self.parent),
                state_path=str(self.state),
                unit_dir=str(self.units),
                feature_allowed=True
            )

    def test_receipt_blocks_after_rename(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        rename = rt.os.rename

        def interrupted(src, dst):
            self.assertTrue(
                self.archive_receipt().exists()
            )

            rename(src, dst)

            self.assertFalse(self.tx.exists())
            self.assertTrue(
                self.archive_guard_blocked()
            )

            raise PowerLoss("archive")

        with patch.object(
            rt.os, "rename",
            side_effect=interrupted
        ):
            with self.assertRaises(PowerLoss):
                self.execute(archive_verified=True)

        self.assertTrue(
            self.archive_receipt().exists()
        )

        self.assertTrue(
            self.archive_guard_blocked()
        )

        self.assertEqual(
            self.execute(),
            "BLOCKED_ARCHIVE_PENDING"
        )

        self.assertEqual(
            self.execute(archive_verified=True),
            "NO_PENDING"
        )

        self.assertFalse(
            self.archive_receipt().exists()
        )

        self.assertFalse(
            self.archive_guard_blocked()
        )

        self.assert_archived()

    def test_receipt_survives_failed_rename(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        with patch.object(
            rt.os, "rename",
            side_effect=OSError("synthetic")
        ):
            self.assertEqual(
                self.execute(archive_verified=True),
                "NORMALIZATION_RECOVERY_REQUIRED"
            )

        self.assertTrue(self.tx.exists())
        self.assertTrue(
            self.archive_receipt().exists()
        )

        destination = rt._read_archive_pending(
            str(self.parent)
        )

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        self.assertEqual(
            str(self.archives()[0]), destination
        )

        self.assertFalse(
            self.archive_receipt().exists()
        )

    def test_corrupt_archive_receipt_fails_closed(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        journal._write_new(
            str(self.archive_receipt()),
            b"invalid"
        )

        self.system.events.clear()

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_RECOVERY_REQUIRED"
        )

        self.assertTrue(self.tx.exists())
        self.assertTrue(
            self.archive_guard_blocked()
        )

        self.assertEqual(self.system.events, [])

    def test_archive_receipt_missing_destination_blocks(self):
        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_ARCHIVED"
        )

        journal._write_new(
            str(self.archive_receipt()),
            json.dumps({
                "schema": 1,
                "destination":
                    "legacy-normalized-" + "0" * 32
            }).encode()
        )

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_RECOVERY_REQUIRED"
        )

        self.assertTrue(
            self.archive_guard_blocked()
        )

        self.assertTrue(
            self.archive_receipt().exists()
        )

    def test_archive_receipt_path_escape_denied(self):
        self.assertEqual(
            self.execute(), "READY_TO_ARCHIVE"
        )

        journal._write_new(
            str(self.archive_receipt()),
            json.dumps({
                "schema": 1,
                "destination": "../foreign"
            }).encode()
        )

        self.assertEqual(
            self.execute(archive_verified=True),
            "NORMALIZATION_RECOVERY_REQUIRED"
        )

        self.assertTrue(self.tx.exists())
        self.assertTrue(
            self.archive_guard_blocked()
        )


    def test_generated_archive_receipt_is_valid_json(self):

        with journal.locked(str(self.parent)):

            destination = rt._prepare_archive(
                str(self.parent)
            )

            receipt = self.archive_receipt()

            data = receipt.read_bytes()

            self.assertEqual(
                data[-1:], bytes([10])
            )

            record = json.loads(data)

            self.assertEqual(record["schema"], 1)

            self.assertEqual(
                set(record),
                {"schema", "destination"}
            )

            self.assertEqual(
                record["destination"],
                Path(destination).name
            )

            self.assertEqual(
                rt._read_archive_pending(
                    str(self.parent)
                ),
                destination
            )

            self.assertEqual(
                receipt.stat().st_mode & 0o777,
                0o600
            )

            self.assertEqual(
                rt._prepare_archive(
                    str(self.parent)
                ),
                destination
            )

            self.assertEqual(
                receipt.read_bytes(),
                data
            )

        self.assertTrue(self.tx.exists())
        self.assertEqual(self.archives(), [])
        self.assertEqual(self.system.events, [])










if __name__ == "__main__":
    unittest.main()
