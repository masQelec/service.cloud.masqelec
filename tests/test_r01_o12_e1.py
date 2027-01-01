"""NORMAL retirement is history, not an active gaming lease."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lib import gaming, quiesce as q

SPEC = importlib.util.spec_from_file_location("sender_e1", Path(__file__).resolve().parents[1] /
    "service.cloud.masqelec/tools/gaming_runtime_evidence_delivery.py")
sender = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sender)
BOOT = "9781405a-73af-4751-b01c-c3fad339648b"
SID = "662da44c-f8fe-4e2d-850a-86d9def8ab7c"

class Retirement(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.session = {"id": SID, "boot_id": BOOT, "mode": "NORMAL",
                        "confirmed_at": 1, "kodi_invocation": "a"*32}
        self.pin = {"session": SID, "boot": BOOT}
        self.write(gaming.SESSION, self.session)
        self.write(gaming.MIXED_VIEW, self.pin)
        self.write(q.DOWNLOAD_NAVIGATION, self.pin)
        self.write("retired-"+SID, {"result":"RELEASED"})

    def write(self, name, value):
        q.write_state(self.root, name, value)

    def test_retired_history_preserved(self):
        before = {p.name:p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(sender.retired_snapshot(self.root, BOOT)[0], self.session)
        self.assertEqual(before, {p.name:p.read_bytes() for p in self.root.iterdir()})

    def test_missing_retirement(self):
        (self.root/("retired-"+SID)).unlink()
        with self.assertRaises(ValueError):
            sender.retired_snapshot(self.root, BOOT)

    def test_game_and_old_boot(self):
        self.write(gaming.MIXED_GAME, {})
        with self.assertRaises(ValueError):
            sender.retired_snapshot(self.root, BOOT)
        (self.root/gaming.MIXED_GAME).unlink()
        with self.assertRaises(ValueError):
            sender.retired_snapshot(self.root, SID)

    def test_unrelated_view_and_active_session(self):
        self.write(gaming.MIXED_VIEW, {"session": BOOT, "boot": BOOT})
        with self.assertRaises(ValueError):
            sender.retired_snapshot(self.root, BOOT)
        self.write(gaming.MIXED_VIEW, self.pin)
        self.write(gaming.SESSION, dict(self.session, mode="GAMING"))
        with self.assertRaises(ValueError):
            sender.retired_snapshot(self.root, BOOT)

    def test_kodi_old_invocation_or_game_running(self):
        from lib import gaming_mixed
        bootfile = self.root/"boot"
        bootfile.write_text(BOOT)
        with patch.object(sender.q,"ROOT",self.root), patch.object(gaming,"BOOT",bootfile), \
             patch.object(sender.gaming_editorial,"role",return_value="MASTER"), \
             patch.object(gaming_mixed,"game_unit",return_value=("EXITED","")), \
             patch.object(gaming,"recovery_safe",return_value="a"*32):
            self.assertFalse(sender.idle())
        with patch.object(sender.q,"ROOT",self.root), patch.object(gaming,"BOOT",bootfile), \
             patch.object(sender.gaming_editorial,"role",return_value="MASTER"), \
             patch.object(gaming_mixed,"game_unit",return_value=("RUNNING","")), \
             patch.object(gaming,"recovery_safe") as proof:
            self.assertFalse(sender.idle())
            proof.assert_not_called()

    def test_positive_idle_and_race(self):
        from lib import gaming_mixed, tvheadend_activity, rclone_two_mount_kodi_idle
        from types import SimpleNamespace
        bootfile = self.root/"boot"
        bootfile.write_text(BOOT)
        with patch.object(sender.q,"ROOT",self.root), patch.object(gaming,"BOOT",bootfile), \
             patch.object(sender.gaming_editorial,"role",return_value="MASTER"), \
             patch.object(gaming_mixed,"game_unit",return_value=("EXITED","")), \
             patch.object(gaming,"recovery_safe",return_value="b"*32), \
             patch.object(rclone_two_mount_kodi_idle,"is_playback_idle",return_value=True), \
             patch.object(tvheadend_activity,"check_tvh_activity",return_value=SimpleNamespace(allowed=True)) as tvh:
            self.assertTrue(sender.idle())
            def changed(*a, **k):
                self.write(gaming.MIXED_GAME, {})
                return SimpleNamespace(allowed=True)
            tvh.side_effect = changed
            self.assertFalse(sender.idle())

class Overlay(unittest.TestCase):
    def setUp(self):
        import sys
        tools = Path(__file__).resolve().parents[1]/"service.cloud.masqelec/tools"
        sys.path.insert(0,str(tools))
        self.addCleanup(sys.path.remove,str(tools))
        import gaming_e1_overlay as overlay
        self.overlay = overlay
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.src, self.dst, self.backup = (base/x for x in ("src","dst","backup"))
        for root in (self.src,self.dst):
            root.mkdir()
            (root/"lib").mkdir()
            (root/"tools").mkdir()
            (root/"lib/dependency.py").write_text("x=1\n")
        self.backup.mkdir()
        self.old = b"x=1\n"
        self.new = b"x=2\n"
        self.names = {"lib/added.py":None,"lib/changed.py":overlay.blob(self.old)}
        for name in self.names:
            (self.src/name).write_bytes(self.new)
        (self.dst/"lib/changed.py").write_bytes(self.old)
        self.addCleanup(patch.stopall)
        patch.object(overlay,"FILES",self.names).start()

    def test_plan_and_rollback_interrupted(self):
        o=self.overlay
        rows=o.plan(self.src,self.dst)
        self.assertEqual(set(rows),set(self.names))
        (self.backup/"lib__changed.py").write_bytes(self.old)
        o.replace(self.dst/"lib/added.py",self.new,0o644)
        o.restore(self.dst,self.src,self.backup,rows)
        self.assertFalse((self.dst/"lib/added.py").exists())
        self.assertEqual((self.dst/"lib/changed.py").read_bytes(),self.old)
        for name in rows:
            o.replace(self.dst/name,self.new,0o644)
        self.assertEqual(o.plan(self.src,self.dst),{})
        o.restore(self.dst,self.src,self.backup,rows)
        self.assertEqual(o.plan(self.src,self.dst),rows)

    def test_conflict_blocks_without_overwriting(self):
        o=self.overlay
        rows=o.plan(self.src,self.dst)
        (self.backup/"lib__changed.py").write_bytes(self.old)
        (self.dst/"lib/added.py").write_bytes(b"x=3\n")
        with self.assertRaises(ValueError):
            o.restore(self.dst,self.src,self.backup,rows)
        self.assertEqual((self.dst/"lib/added.py").read_bytes(),b"x=3\n")
        with self.assertRaises(ValueError):
            o.plan(self.src,self.dst)
        (self.dst/"lib/added.py").unlink()
        (self.dst/"lib/dependency.py").write_text("x=3\n")
        with self.assertRaisesRegex(ValueError,"DEPENDENCY_DIVERGED"):
            o.plan(self.src,self.dst)

    def test_multiple_ancestor_pins_exact_rollback(self):
        import hashlib
        o=self.overlay
        alt=b"x=0\n"
        rel="lib/changed.py"
        self.names[rel]=(o.blob(self.old),o.blob(alt))
        with patch.object(o,"ORIGINAL_SHA256",{
            o.blob(self.old):hashlib.sha256(self.old).hexdigest(),
            o.blob(alt):hashlib.sha256(alt).hexdigest()}):
            for original in (self.old,alt):
                (self.dst/rel).write_bytes(original)
                rows=o.plan(self.src,self.dst)
                self.assertEqual(rows[rel]["before"],o.blob(original))
                (self.backup/"lib__changed.py").write_bytes(original)
                for name,row in rows.items():
                    o.replace(self.dst/name,self.new,row["mode"])
                o.restore(self.dst,self.src,self.backup,rows)
                self.assertEqual((self.dst/rel).read_bytes(),original)
                self.assertEqual(o.plan(self.src,self.dst),rows)
            (self.dst/rel).write_bytes(b"x=3\n")
            with self.assertRaisesRegex(ValueError,"OVERLAY_CONFLICT"):
                o.plan(self.src,self.dst)

    def test_independent_sha256_and_grouped_conflicts(self):
        o=self.overlay
        rel="lib/changed.py"
        with patch.object(o,"ORIGINAL_SHA256",{o.blob(self.old):"0"*64}):
            (self.dst/"lib/dependency.py").write_text("x=3\n")
            (self.dst/"lib/extra.py").write_text("x=4\n")
            with self.assertRaises(o.PlanConflict) as result:
                o.plan(self.src,self.dst)
            self.assertEqual(set(result.exception.reasons),{
                "DEPENDENCY_DIVERGED:lib/dependency.py",
                "DEPENDENCY_DIVERGED:lib/extra.py",
                "OVERLAY_CONFLICT:lib/changed.py"})
            self.assertEqual((self.dst/rel).read_bytes(),self.old)
