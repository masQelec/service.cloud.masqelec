"""Synthetic trees only. No FUSE mount, network or credentials."""
import hashlib
import io
from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock
import unittest
from concurrent.futures import ThreadPoolExecutor

from lib.gaming_native_tree import VerifiedTree, FencedSource

def file(path, data):
    return {"path":path,"kind":"file","bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}

class Source:
    def __init__(self):
        self.data={"gamedata/.prepared":b"x","gamedata/a":b"abcdef","gamedata/b":b"123456",
                   "gamedata/zero":b""}
        self.opens=[]
        self.online=True
    def check(self):
        if not self.online: raise OSError("OFFLINE")
    def verify(self,name,size):
        self.check()
    @contextmanager
    def open(self,name,size):
        self.opens.append(name)
        yield io.BytesIO(self.data[name])

class NativeTree(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source=Source()
        rows=[{"path":p,"kind":"directory"} for p in ("embedded","embedded/empty","gamedata")]
        rows += [file(p,d) for p,d in self.source.data.items()]
        selection=SimpleNamespace(port={"entries":sorted(rows,key=lambda r:r["path"])},
                                  check=lambda identity: None)
        self.tree=VerifiedTree(selection,self.source,Path(self.tmp.name),budget=8)
        self.addCleanup(self.tree.close)
    def test_on_demand_and_empty_directories(self):
        self.assertIn("embedded/empty",self.tree.directories())
        self.assertEqual(self.source.opens,[])
        self.assertEqual(self.tree.read("gamedata/a",2,3),b"cde")
        self.assertEqual(self.tree.read("gamedata/a",5,8),b"f")
        self.assertEqual(self.source.opens,["gamedata/a"])
        self.tree.verify_open("gamedata/zero")
        self.assertIn("gamedata/zero",self.source.opens)
    def test_metadata_before_attach_never_reads_payload(self):
        self.tree.close()
        def deny():
            raise PermissionError("NATIVE_NOT_RUNNING")
        tree = VerifiedTree(self.tree.selection, self.source, self.tmp.name, budget=8,
                            metadata_guard=lambda: None, read_guard=deny)
        self.addCleanup(tree.close)
        self.assertIn("embedded/empty", tree.directories())
        self.assertEqual(len(tree.layout(None)[2]), 4)
        self.assertEqual(tree.filesystem_info()["entries"], 8)
        self.assertEqual(self.source.opens, [])
        with self.assertRaises(PermissionError):
            tree.verify_open("gamedata/zero")
        self.assertEqual(self.source.opens, [])
        self.assertTrue(tree.failed)

    def test_watchdog_fault_is_sticky_during_blocked_read(self):
        from threading import Event, Thread
        entered, unblock = Event(), Event()
        now = [0]
        self.tree.close()
        @contextmanager
        def delayed(name,size):
            entered.set()
            unblock.wait(3)
            yield io.BytesIO(b"abcdef")
        self.source.open = delayed
        tree = VerifiedTree(self.tree.selection, self.source, self.tmp.name, budget=8, clock=lambda:now[0])
        outcome = []
        def read():
            try:
                outcome.append(tree.read("gamedata/a",0,1))
            except ValueError as error:
                outcome.append(str(error))
        thread=Thread(target=read)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            now[0] = 31
            self.assertTrue(tree.stalled(30))
        finally:
            unblock.set()
            thread.join(3)
            tree.close()
        self.assertEqual(outcome,["NATIVE_RESERVATION_FAULTED"])

    def test_lru(self):
        self.tree.read("gamedata/a",0,1)
        self.tree.read("gamedata/b",0,1)
        self.assertNotIn("gamedata/a",self.tree.cache)
        self.assertLessEqual(self.tree.used,8)
        self.tree.read("gamedata/a",0,1)
        self.assertEqual(self.source.opens.count("gamedata/a"),2)
    def test_hash_failure_sticky(self):
        self.source.data["gamedata/a"]=b"xxxxxx"
        with self.assertRaisesRegex(ValueError,"NATIVE_HASH_MISMATCH"):
            self.tree.read("gamedata/a",0,1)
        self.assertEqual(self.tree.used,0)
        with self.assertRaises(ValueError): self.tree.read("gamedata/b",0,1)
    def test_short_and_extra(self):
        self.source.data["gamedata/a"]=b"abc"
        with self.assertRaisesRegex(ValueError,"NATIVE_SHORT_READ"):
            self.tree.verify_open("gamedata/a")
    def test_empty_tampered(self):
        self.source.data["gamedata/zero"]=b"!"
        with self.assertRaisesRegex(ValueError,"NATIVE_SOURCE_GREW"):
            self.tree.verify_open("gamedata/zero")
    def test_concurrent_single_flight(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(lambda _:self.tree.read("gamedata/a",0,6), range(20)))
        self.assertEqual(result,[b"abcdef"]*20)
        self.assertEqual(self.source.opens,["gamedata/a"])
    def test_offline_cache_hit(self):
        self.tree.read("gamedata/a",0,1)
        self.source.online=False
        with self.assertRaises(OSError): self.tree.read("gamedata/a",0,1)
        self.source.online=True
        with self.assertRaises(ValueError): self.tree.read("gamedata/a",0,1)
    def test_unlisted_path(self):
        with self.assertRaises(ValueError): self.tree.read("../galaxy.aarch64",0,1)
    def test_cache_anonymous_and_cleanup(self):
        self.tree.verify_open("gamedata/a")
        self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
        self.tree.close()
        self.assertEqual(self.tree.used,0)
        with self.assertRaises(ValueError): self.tree.read("gamedata/a",0,1)

class SourceFence(unittest.TestCase):
    def test_change_after_cached_read_is_rejected(self):
        receipts = [{"id":"11"},{"id":"12"}]
        direct = Mock()
        direct.mount = Path("/cloud")
        direct.online.return_value = {"route":"AVAILABLE"}
        direct.receipts.return_value = receipts
        direct.remote_identity.return_value = [1,2,6,3,4]
        direct.remote_stream.side_effect = lambda *a: self.stream()
        sel = SimpleNamespace(port={"remote_root":"ports/test/revisions/r","entries":[
            {"path":"embedded","kind":"directory"}, {"path":"gamedata","kind":"directory"},
            file("gamedata/.prepared",b"abcdef")]})
        source=FencedSource(direct,sel,receipts,lambda:None)
        with tempfile.TemporaryDirectory() as tmp:
            tree=VerifiedTree(sel,source,tmp,budget=8)
            self.addCleanup(tree.close)
            self.assertEqual(tree.read("gamedata/.prepared",0,1),b"a")
            direct.remote_identity.return_value = [1,2,6,3,5]
            with self.assertRaisesRegex(ValueError,"NATIVE_SOURCE_CHANGED"):
                tree.read("gamedata/.prepared",0,1)
            self.assertTrue(tree.failed)
    @contextmanager
    def stream(self):
        yield io.BytesIO(b"abcdef")

class FUSELab(unittest.TestCase):
    @unittest.skipUnless(__import__("importlib").util.find_spec("pyfuse3")
                         and __import__("os").path.exists("/dev/fuse"), "LAB FUSE tools")
    def test_native_tree_posix(self):
        import sys
        import trio
        from lib.gaming_projection import Projection, run_projected
        source=Source()
        entries=[{"path":p,"kind":"directory"} for p in ("embedded","embedded/empty","gamedata")]
        entries += [file(p,d) for p,d in source.data.items()]
        selection=SimpleNamespace(port={"entries":sorted(entries,key=lambda r:r["path"])},
                                  check=lambda identity: None)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"cache").mkdir(mode=0o700)
            (root/"mount").mkdir(mode=0o700)
            tree=VerifiedTree(selection,source,root/"cache",budget=8)
            try:
                view=Projection(tree,{})
                code="""import os,sys,pathlib
root=pathlib.Path(sys.argv[1])
assert (root/'embedded/empty').is_dir()
assert os.statvfs(root).f_bavail == 0
assert (root/'gamedata/zero').read_bytes()==b''
with (root/'gamedata/a').open('rb') as f:
    f.seek(2)
    assert f.read(3)==b'cde'
try:
    (root/'gamedata/a').open('wb')
except OSError:
    pass
else:
    raise AssertionError('write was allowed')
assert not (root/'galaxy.aarch64').exists()
"""
                result=trio.run(lambda:run_projected(view,root/"mount",
                    [sys.executable,"-c",code,str(root/"mount")],timeout=10))
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertNotIn("gamedata/b",source.opens)
            finally:
                tree.close()
