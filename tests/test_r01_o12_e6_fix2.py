"""Retired NORMAL navigation is not a game. No live state or device calls."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from lib import quiesce as q
from lib import gaming, gaming_mixed as mixed

p = Path(__file__).resolve().parents[1]/"service.cloud.masqelec/tools/gaming_squashfs_master.py"
spec = importlib.util.spec_from_file_location("e6_master", p)
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)

BOOT = "9781405a-73af-4751-b01c-c3fad339648b"
SID = "662da44c-f8fe-4e2d-850a-86d9def8ab7c"
OLD = "8"*32
CURRENT = "9"*32


class Idle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = dict(id=SID, boot_id=BOOT, mode="NORMAL", source="USB",
                            resources=[], started=10.0, confirmed_at=11.0, kodi_invocation=OLD)
        self.view = dict(boot=BOOT, session=SID, generation="a"*64, expires_at=100,
                         extended="arcade-cache/1", native_selection={"port_id":"fixture"})

    def seed(self):
        q.write_state(self.root, gaming.SESSION, self.session)
        q.write_state(self.root, mixed.VIEW, self.view)
        q.write_state(self.root, "retired-"+SID, {"result":"RELEASED"})

    def check(self, restored=CURRENT):
        with pilot.pilot_fence(self.root):
            pilot.idle_session(self.root, BOOT, restored)

    def test_idle_without_states(self):
        self.check()

    def test_released_usb_view_preserved(self):
        self.seed()
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        self.check()
        self.assertEqual(before,{name:(self.root/name).read_bytes() for name in before})
        self.assertEqual(q.read_state(self.root,mixed.VIEW),self.view)
        self.assertFalse(q.closed(self.root))

    def test_cancelled_local_without_view(self):
        self.session.update(source="LOCAL")
        self.session.pop("confirmed_at")
        self.session.pop("kodi_invocation")
        q.write_state(self.root,gaming.SESSION,self.session)
        q.write_state(self.root,"retired-"+SID,{"result":"CANCELLED"})
        self.check()

    def test_active_or_untrusted_session_rejected(self):
        for change in (dict(mode="GAMING"),dict(mode="DRAINING"),dict(source="CLOUD"),
                       dict(resources=["fixture"]),dict(boot_id="other"),dict(id="invalid"),
                       dict(local_pilot=True)):
            with self.subTest(change=change):
                self.seed()
                q.write_state(self.root,gaming.SESSION,{**self.session,**change})
                with self.assertRaisesRegex(ValueError,"SESSION_ACTIVE"):
                    self.check()

    def test_missing_retirement_rejected(self):
        self.seed()
        (self.root/("retired-"+SID)).unlink()
        with self.assertRaisesRegex(ValueError,"RETIREMENT_UNVERIFIED"):
            self.check()

    def test_original_kodi_not_restored(self):
        self.seed()
        with self.assertRaisesRegex(ValueError,"KODI_RECOVERY_PROOF_REQUIRED"):
            self.check(OLD)

    def test_view_inconsistent_rejected(self):
        for change in (dict(boot="other"),dict(session="other"),dict(generation="invalid"),
                       dict(expires_at=None)):
            with self.subTest(change=change):
                self.seed()
                q.write_state(self.root,mixed.VIEW,{**self.view,**change})
                with self.assertRaisesRegex(ValueError,"VIEW_UNVERIFIED"):
                    self.check()

    def test_orphan_view_rejected(self):
        q.write_state(self.root,mixed.VIEW,self.view)
        with self.assertRaisesRegex(ValueError,"SESSION_ACTIVE"):
            self.check()

    def test_any_game_or_legacy_token_rejected(self):
        self.seed()
        q.write_state(self.root,mixed.GAME,{"state":"PREPARING"})
        with self.assertRaisesRegex(ValueError,"SESSION_ACTIVE"):
            self.check()
        (self.root/mixed.GAME).unlink()
        request=self.root/"request"
        request.write_text("a"*32); request.chmod(0o600)
        with self.assertRaisesRegex(ValueError,"SESSION_ACTIVE"):
            self.check()

    def test_all_existing_locks_exclude_concurrent_admission(self):
        self.seed()
        for name in ("mixed-work","admission","squashfs-policy"):
            with self.subTest(lock=name):
                with q._lock(name,mixed.EXCLUSIVE,self.root):
                    with self.assertRaises(BlockingIOError):
                        self.check()
                # Partial acquisition releases already obtained locks.
                self.check()
        with pilot.pilot_fence(self.root):
            for name in ("mixed-work","admission","squashfs-policy"):
                with self.assertRaises(BlockingIOError):
                    with q._lock(name,mixed.EXCLUSIVE,self.root):
                        pass
        self.check()

    def test_retired_view_cannot_launch_and_backend_admission_busy(self):
        self.seed()
        owner=SimpleNamespace(root=self.root,boot=BOOT)
        with self.assertRaisesRegex(ValueError,"INTERFACE_UNVERIFIED"):
            mixed.Mixed.interface(owner,SID)
        bootfile=self.root/"boot-fixture"
        bootfile.write_text(BOOT)
        req=dict(version=1,operation="prepare_gaming",boot_id=BOOT,
                 session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                 source="USB",resources=[])
        with pilot.pilot_fence(self.root):
            result=gaming.command(req,root=self.root,boot=bootfile)
            self.assertEqual(result["reason"],"ADMISSION_BUSY")
        self.assertEqual(q.read_state(self.root,gaming.SESSION),self.session)

    def test_safe_checks_real_game_and_kodi_proofs_first(self):
        with patch.object(gaming,"recovery_safe",return_value=None), \
                patch.object(mixed,"game_unit") as game:
            with self.assertRaisesRegex(ValueError,"KODI_RECOVERY_PROOF_REQUIRED"):
                pilot.safe()
            game.assert_not_called()
        with patch.object(gaming,"recovery_safe",return_value=CURRENT), \
                patch.object(mixed,"game_unit",return_value=("RUNNING","x")), \
                patch.object(pilot,"idle_session") as idle:
            with self.assertRaisesRegex(ValueError,"GAME_ACTIVE"):
                pilot.safe()
            idle.assert_not_called()


if __name__=="__main__":
    unittest.main()
