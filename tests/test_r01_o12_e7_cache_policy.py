from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from lib import gaming_squashfs_cache_policy as p
from lib import gaming_squashfs_runtime as sr

class CachePolicy(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.disk=lambda _:SimpleNamespace(total=32*p.GIB,free=20*p.GIB)
    def settings(self,raw):
        (self.root/"settings.xml").write_text(raw)
        (self.root/"settings.xml").chmod(0o600)
    def test_auto_and_manual(self):
        a=p.read(self.root,disk_usage=self.disk)
        self.assertEqual(a["budget"],16*p.GIB)
        self.assertEqual(a["floor"],2*p.GIB)
        self.settings('<settings><setting id="gaming_cache_auto">false</setting><setting id="gaming_cache_budget_gib">10</setting><setting id="gaming_cache_reserve_gib">3</setting></settings>')
        b=p.read(self.root,disk_usage=self.disk)
        self.assertEqual(b["budget"],10*p.GIB)
        self.assertEqual(b["floor"],3*p.GIB)
        self.assertEqual(p.pinned({"squashfs_cache_policy":a}),a)
        self.assertEqual(p.pinned({}),p.LEGACY)
    def test_invalid_fails_closed(self):
        for bad in ('<settings>', '<settings><setting id="gaming_cache_auto">wrong</setting></settings>', '<settings><setting id="gaming_cache_reserve_gib">0</setting></settings>', '<settings><setting id="gaming_cache_auto">true</setting><setting id="gaming_cache_auto">true</setting></settings>'):
            self.settings(bad)
            with self.assertRaises(ValueError):
                p.read(self.root,disk_usage=self.disk)
    def test_flags_and_low_space(self):
        row=p.read(self.root,disk_usage=self.disk)
        config=dict(read_chunk_mib=4,read_streams=1,read_ahead_mib=16)
        argv=[v for kv in sr.profile_options(self.root,config,row).items() for v in kv]
        sr.check_profile(argv,self.root,config,row)
        with self.assertRaises(ValueError):
            sr.check_profile(argv,self.root,config,p.LEGACY)
        self.assertFalse(p.background_space(self.root,2*p.GIB,disk_usage=lambda _:SimpleNamespace(free=2*p.GIB)))
    def test_pressure_gate(self):
        from lib import gaming_squashfs_adaptive as a
        self.assertEqual(a.rate_for(4*1024**2,media_idle=True,foreground_busy=False,cpu=20,iowait=0,space_ok=False),(0,"PRESSURE"))
    def test_usage_readonly_symlink(self):
        v=self.root/"vfs";v.mkdir()
        (v/"image").write_bytes(b"x"*4096)
        self.assertEqual(p.usage(self.root)["files"],1)
        self.assertFalse(p.usage(self.root,limit=0)["complete"])
        (v/"outside").symlink_to(self.root)
        with self.assertRaises(ValueError):
            p.usage(self.root)

    def test_offline_reset_only_cache(self):
        from unittest.mock import patch
        import gaming_squashfs_cache_clear as clear
        c=self.root/"native-squashfs-vfs";c.mkdir(mode=0o700)
        (c/"vfs").mkdir()
        (c/"vfs"/"image").write_bytes(b"cache")
        (c/"vfsMeta").mkdir()
        (c/"vfsMeta"/"image").write_bytes(b"metadata")
        saves=self.root/"saves";saves.write_bytes(b"save")
        with patch.object(clear.volumes,"mount_rows",return_value=[]):
            clear.retire(c)
        self.assertEqual(list(c.iterdir()),[])
        self.assertEqual(saves.read_bytes(),b"save")
        self.assertEqual(list(self.root.glob(".gaming-cache-retired-*")),[])

    def test_reset_refuses_reservation_and_unknown_files(self):
        from unittest.mock import patch
        import gaming_squashfs_cache_clear as clear
        c=self.root/"native-squashfs-vfs";c.mkdir(mode=0o700)
        (c/"unknown").write_bytes(b"preserve")
        with patch.object(clear.volumes,"mount_rows",return_value=[]):
            with self.assertRaises(ValueError):
                clear.retire(c)
        self.assertEqual((c/"unknown").read_bytes(),b"preserve")

    def test_insecure_settings_rejected(self):
        self.settings('<settings/>')
        (self.root/"settings.xml").chmod(0o664)
        with self.assertRaisesRegex(ValueError,"SQUASHFS_CACHE_SETTINGS"):
            p.read(self.root,disk_usage=self.disk)

class OfflineMaintenance(TestCase):
    def setUp(self):
        from unittest.mock import patch
        from lib import gaming_squashfs_cache_maintenance as m
        from lib import gaming_slot3_runtime as slot, gaming_squashfs_volume as volumes
        self.m=m
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.cache=self.root/m.CACHE
        self.cache.mkdir(mode=0o700)
        for obj,name,value in ((slot,"topology","ABSENT"),(volumes,"mount_rows",[])):
            patcher=patch.object(obj,name,return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
    def image(self,port,digit,stamp,dirty=False):
        import json
        relative=f"ports/{port}/"+digit*64+"/game.squashfs"
        for lane in ("vfs","vfsMeta"):
            f=self.cache/lane/self.m.REMOTE/relative
            f.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            if lane=="vfs":
                f.write_bytes(b"x"*8192)
            else:
                f.write_text(json.dumps(dict(Size=8192,Dirty=dirty,Fingerprint="test",ATime=stamp)))
            f.chmod(0o600)
        # Explicit modes independent of Ubuntu's umask.
        for folder in self.cache.rglob("*"):
            if folder.is_dir():
                folder.chmod(0o700)
        return relative
    def test_lru_preserves_selected_and_dirty(self):
        a=self.image("old","a","2026-01-01T00:00:00Z")
        b=self.image("new","b","2026-02-01T00:00:00Z")
        c=self.image("active","c","2025-01-01T00:00:00Z")
        self.image("dirty","d","2024-01-01T00:00:00Z",True)
        rows=self.m.inventory(self.cache)
        self.assertEqual(len(rows),4)
        self.assertEqual([r["image"] for r in self.m.candidates(self.cache,c,8192,65536,0,
                          disk_usage=lambda _:SimpleNamespace(free=0))],[a,b])
        self.m.reclaim(self.cache,c,8192,65536,0,
                       disk_usage=lambda _:SimpleNamespace(free=0 if (self.cache/"vfs"/self.m.REMOTE/a).exists() else 8192))
        self.assertEqual({r["image"] for r in self.m.inventory(self.cache)}, {b,c,"ports/dirty/"+"d"*64+"/game.squashfs"})
    def test_interrupted_pair_cleanup(self):
        a=self.image("one","a","2026-01-01T00:00:00Z")
        b=self.image("two","b","2026-01-01T00:00:00Z")
        from lib import quiesce as q
        q.write_state(self.cache,self.m.INTENT,{"image":a})
        (self.cache/"vfsMeta"/self.m.REMOTE/a).unlink()
        self.m.recover(self.cache)
        self.assertFalse(self.m.pending(self.cache))
        self.assertEqual([r["image"] for r in self.m.inventory(self.cache)],[b])
        self.m.recover(self.cache)
    def test_interrupted_full_cleanup(self):
        self.image("one","a","2026-01-01T00:00:00Z")
        trash=self.root/(".gaming-cache-retired-"+"a"*32)
        self.cache.rename(trash)
        self.m.recover(self.cache)
        self.assertTrue(self.cache.is_dir())
        self.assertFalse(trash.exists())
    def test_mount_proof_and_traversal(self):
        from unittest.mock import patch
        from lib import gaming_slot3_runtime as slot
        a=self.image("one","a","2026-01-01T00:00:00Z")
        with patch.object(slot,"topology",return_value="SLOT_PRESENT"):
            with self.assertRaisesRegex(ValueError,"CACHE_MOUNT_ACTIVE"):
                self.m.remove(self.cache,a)
        with self.assertRaisesRegex(ValueError,"CACHE_IMAGE_PATH"):
            self.m.remove(self.cache,"ports/../"+"a"*64+"/game.squashfs")
        self.assertEqual(len(self.m.inventory(self.cache)),1)
    def test_roles(self):
        for role in ("MASTER","CLIENT"):
            self.assertTrue(self.m.role_allowed(role))
        self.assertFalse(self.m.role_allowed("UNKNOWN"))

    def test_explicit_ng_role_equivalence_no_ne_grant(self):
        from unittest.mock import patch
        from lib import gaming_editorial, gaming_port_calibration_platform as platform
        for role in ("MASTER","CLIENT","UNKNOWN"):
            with patch.object(gaming_editorial,"role",return_value=role), \
                 patch.object(sr.os,"geteuid",return_value=0), \
                 patch.object(sr.shutil,"which",return_value="/tool"), \
                 patch.object(Path,"read_text",return_value="squashfs"), \
                 patch.object(platform,"target",return_value=platform.TARGETS["NG"]):
                self.assertEqual(sr.platform_ready(),role!="UNKNOWN")
        with patch.object(platform,"target",return_value=platform.TARGETS["NE"]):
            self.assertFalse(sr.platform_ready())

    def test_manual_port_all_revisions_preserve_other_port(self):
        from unittest.mock import patch
        from contextlib import nullcontext
        from lib import quiesce as q
        from tools import gaming_squashfs_master as pilot
        a=self.image("one","a","2026-01-01T00:00:00Z")
        b=self.image("one","b","2026-02-01T00:00:00Z")
        c=self.image("two","c","2026-02-01T00:00:00Z")
        q.write_state(self.root,self.m.REQUEST,{"port":"ports/one"})
        with patch.object(pilot,"pilot_fence",return_value=nullcontext()), \
             patch.object(pilot,"safe"), \
             patch.object(self.m,"signed_requirement",return_value=None):
            self.m.mount_maintenance("boot",self.root)
        self.assertEqual([r["image"] for r in self.m.inventory(self.cache)],[c])
        self.assertIsNone(self.m.queued(self.root))
