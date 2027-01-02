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
