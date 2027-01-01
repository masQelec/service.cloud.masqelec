"""Offline GM-R10 regression: no service or mount changes, no remote access."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
import stat

import gaming_rclone_binary as rb
import gaming_remote_qualification as q
import gaming_manager_mount as mm
from gaming_import_transfer import Rclone

LOCAL = Path("/usr/local/bin/rclone")
DIST = Path("/usr/bin/rclone")
MOUNT = Path("/home/ubuntu/GamingCloud")


def info(mode=stat.S_IFREG | 0o755, uid=0, ino=10):
    return SimpleNamespace(st_mode=mode, st_uid=uid, st_dev=1, st_ino=ino,
                           st_size=123, st_mtime_ns=4, st_ctime_ns=5)


class Resolver(unittest.TestCase):
    def test_running_selects_loaded_local_not_distro(self):
        for selected in (LOCAL,DIST):
            exe=Mock()
            exe.resolve.return_value=selected
            exe.stat.return_value=info(ino=20)
            proc=Mock(); proc.__truediv__=Mock(return_value=exe)
            with patch.object(rb,"secure_path",return_value=(str(selected),rb.identity(info(ino=20)))) as secure, \
                 patch.object(Path,"resolve",autospec=True,side_effect=lambda p,**kw:p):
                self.assertEqual(rb.running(proc),(str(selected),rb.identity(info(ino=20))))
                secure.assert_called_once_with(selected)

    def test_untrusted_or_replaced_binary(self):
        exe=Mock(); proc=Mock(); proc.__truediv__=Mock(return_value=exe)
        exe.stat.return_value=info(ino=20)
        with patch.object(Path,"resolve",autospec=True,side_effect=lambda p,**kw:p):
            exe.resolve.return_value=Path("/home/ubuntu/bin/rclone")
            with self.assertRaisesRegex(ValueError,"UNTRUSTED"): rb.running(proc)
            exe.resolve.return_value=LOCAL
            with patch.object(rb,"secure_path",return_value=(str(LOCAL),rb.identity(info(ino=21)))):
                with self.assertRaisesRegex(ValueError,"CHANGED"): rb.running(proc)

    def test_installation_permissions(self):
        good_dir=info(stat.S_IFDIR|0o755)
        for bad in (info(uid=1000),info(stat.S_IFREG|0o775),info(stat.S_IFREG|0o4755),info(stat.S_IFREG|0o644)):
            with patch.object(Path,"stat",autospec=True,side_effect=lambda p,**kw:bad if p==LOCAL else good_dir), \
                 patch.object(Path,"lstat",return_value=bad), patch.object(Path,"resolve",return_value=LOCAL):
                with self.assertRaisesRegex(ValueError,"UNTRUSTED"): rb.secure_path(LOCAL)
        with patch.object(Path,"stat",return_value=info(stat.S_IFDIR|0o777)):
            with self.assertRaisesRegex(ValueError,"UNTRUSTED"): rb.secure_path(LOCAL)

    def test_installed_priority_and_missing(self):
        with patch.object(rb,"secure_path",side_effect=[FileNotFoundError(),(str(DIST),(1,2,3,4,5))]), \
             patch.object(Path,"is_symlink",return_value=False):
            self.assertEqual(rb.installed(),str(DIST))
        with patch.object(rb,"secure_path",return_value=(str(LOCAL),(1,2,3,4,5))) as check:
            self.assertEqual(Rclone("/tmp/lab","/dev/null").args("lsjson")[0],str(LOCAL))
            check.assert_called_once_with(LOCAL)


class Discovery(unittest.TestCase):
    def setUp(self):
        self.proc=Mock(); self.proc.name="908545"
        self.proc.stat.return_value=info(uid=os.geteuid())
        self.args=[str(LOCAL),"mount",q.REMOTE,str(MOUNT),"--config=/private/account3.conf",
                   "--cache-dir=/private/cache","--vfs-cache-mode=full"]
        self.cmd=Mock(); self.env=Mock()
        self.cmd.read_bytes.side_effect=lambda: ("\0".join(self.args)+"\0").encode()
        self.env.read_bytes.return_value=b"HOME=/home/ubuntu\0"
        self.proc.__truediv__=Mock(side_effect=lambda part:{"cmdline":self.cmd,"environ":self.env}[part])
        for obj,name,kwargs in [
            (q,"canonical_root",{"return_value":MOUNT}),
            (q,"mount_entry",{"return_value":("995",False)}),
            (Path,"iterdir",{"return_value":[self.proc]}),
            (q,"process_start",{"return_value":"123"}),
            (rb,"running",{"return_value":(str(LOCAL),(1,2,3,4,5))}),
            (q,"private_config",{"return_value":"account-pin"})]:
            mock=patch.object(obj,name,**kwargs); self.addCleanup(mock.stop)
            setattr(self,name,mock.start())

    def test_real_shape_and_direct_command(self):
        binding=q.discover(MOUNT)
        self.assertEqual(binding.binary,str(LOCAL))
        self.assertEqual(binding.pid,908545)
        self.assertEqual(binding.account,"account-pin")
        self.assertEqual(q.DirectRead(binding).args("lsjson")[0],str(LOCAL))
        self.assertEqual(mm.readonly_args(self.args,binding)[0],str(LOCAL))
        self.assertEqual(binding.cache_mode,"full")
        binding.check()
        self.running.return_value=(str(DIST),(1,2,3,4,5))
        with self.assertRaisesRegex(ValueError,"MOUNT_OR_ACCOUNT_CHANGED"): binding.check()

    def test_missing_duplicate_untrusted_and_permission(self):
        self.iterdir.return_value=[]
        with self.assertRaisesRegex(ValueError,"PROCESS_NOT_FOUND"):q.discover(MOUNT)
        self.iterdir.return_value=[self.proc,self.proc]
        with self.assertRaisesRegex(ValueError,"PROCESS_NOT_UNIQUE"):q.discover(MOUNT)
        self.iterdir.return_value=[self.proc]
        self.running.side_effect=ValueError("MOUNT_EXECUTABLE_UNTRUSTED")
        with self.assertRaisesRegex(ValueError,"EXECUTABLE_UNTRUSTED"):q.discover(MOUNT)
        self.running.side_effect=None
        self.env.read_bytes.side_effect=PermissionError()
        with self.assertRaisesRegex(ValueError,"ACCESS_DENIED"):q.discover(MOUNT)

    def test_account_config_and_readonly_gates(self):
        self.env.read_bytes.return_value=b"RCLONE_CONFIG_OTHER=secret\0"
        with self.assertRaisesRegex(ValueError,"OVERRIDES"):q.discover(MOUNT)
        self.env.read_bytes.return_value=b""
        self.mount_entry.return_value=("995",True)
        with self.assertRaisesRegex(ValueError,"READ_ONLY_FLAG_REQUIRED"):q.discover(MOUNT)
        self.mount_entry.return_value=("995",False)
        self.private_config.side_effect=ValueError("CONFIG_NOT_PRIVATE")
        with self.assertRaisesRegex(ValueError,"CONFIG_NOT_PRIVATE"):q.discover(MOUNT)

    def test_process_or_binary_changes(self):
        self.process_start.side_effect=["start","changed"]
        with self.assertRaisesRegex(ValueError,"PROCESS_CHANGED"):q.discover(MOUNT)
        self.process_start.side_effect=None
        self.running.side_effect=[(str(LOCAL),(1,2,3,4,5)),(str(LOCAL),(1,9,3,4,5))]
        with self.assertRaisesRegex(ValueError,"PROCESS_CHANGED"):q.discover(MOUNT)
