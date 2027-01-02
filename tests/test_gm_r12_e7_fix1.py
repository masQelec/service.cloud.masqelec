"""Presentation and exact descriptor verification; no real user data."""
import tempfile
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
import gaming_manager_e7_ui as ui
import gaming_manager_simple_profiles as sp
from test_gm_r07_port_profiler import synthetic

class PremiumPort(unittest.TestCase):
    def test_strategy_and_inheritance(self):
        for strategy,message in (("PRELOAD_FULL","Toda la imagen"),("STREAM_CACHED","Sin precarga inicial"),
                                 ("PRELOAD_PROGRESSIVE","1024 MiB previstos")):
            self.assertEqual(ui.strategy_summary(dict(sp.DEFAULTS,strategy=strategy,preload_mib=1024)),message)
        gid="gc-"+"a"*32
        d=sp.empty();d["global"]={"background_mib_s":3}
        d["ports"][gid]={"common":{"preload_mib":1024},sp.NG:{"background_mib_s":1}}
        self.assertEqual(ui.inherited_values(d,gid,sp.NG)["background_mib_s"],3)
        self.assertEqual(ui.inherited_values(d,gid,sp.NE)["preload_mib"],1024)
        self.assertEqual(ui.inherited_values(d,gid,"common")["preload_mib"],512)
        self.assertEqual(sp.effective(d,gid,sp.NG)["background_mib_s"],1)
        self.assertEqual(sp.effective(d,gid,sp.NE)["background_mib_s"],3)
        self.assertEqual(ui.signed_summary(None,sp.NG),"No comprobado")

    def test_signed_history_is_not_filename_trust(self):
        port,report,_=synthetic();gid="gc-"+"a"*32
        base=sp.generate(port,report,sp.empty(),gid)
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);key=root/"key";pub=root/"pub"
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
            key.chmod(0o600)
            subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",pub],check=True)
            public=pub.read_bytes()
            with patch.object(native,"KEY_SHA",native.sha(public)):
                self.assertIsNone(ui.local_history(root,port,base,public))
                next=sp.draft(port,base,sp.NG,dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_mib=8),2)
                f=root/"descriptor-2.json";f.write_bytes(sq.sign(next,port,key,public));f.chmod(0o600)
                self.assertEqual(ui.local_history(root,port,base,public),next)
                self.assertIn("8 MiB",ui.signed_summary(next,sp.NG))
                self.assertEqual(next["profiles"][sp.NE],base["profiles"][sp.NE])
                f.write_bytes(b"{}")
                with self.assertRaises((ValueError,KeyError)):ui.local_history(root,port,base,public)
