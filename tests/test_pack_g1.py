import json
import importlib.util
import sys
import os
import time
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace
from lib.gaming_pack_fast import Fence, PackTree
from lib.gaming_pack_source import PackSource, sha, MIB
from lib.gaming_native_tree import VerifiedTree
from lib.gaming_pack_pilot import PersistentRangeReader, RangeReader, pread_exact
import test_pack_f2_integration as fixtures


class PackG1(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.PackIntegration()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f=self.fixture

    def tree(self, *, cls=PackTree, guard=None, data=None, index=None, budget=MIB):
        f=self.f
        raw=json.dumps(index or f.index).encode()
        data=f.data if data is None else data
        reader=Mock(side_effect=lambda o,n:data[o:o+n])
        source=PackSource(f.sel,raw,sha(raw),reader,guard or f.guard,budget=budget,workers=1)
        self.addCleanup(source.close)
        obj=cls(f.sel,source,f.root,budget=3*MIB,reserve=MIB)
        self.addCleanup(obj.close)
        return obj,source,reader

    def test_hash_before_first_byte_and_eviction(self):
        tree,source,reader=self.tree()
        tree.verify_open('gamedata/start')
        self.assertEqual(tree.read('gamedata/start',0,5),b'a'*5)
        tree.verify_open('gamedata/end')
        self.assertEqual(tree.read('gamedata/start',0,5),b'a'*5)
        self.assertEqual(tree.metrics['file_verifications'],2)
        self.assertEqual(tree.used,0)
        self.assertFalse(tree.cache)
        self.assertLessEqual(source.cache.used,MIB)
        self.assertGreaterEqual(reader.call_count,3)

    def test_wrong_file_hash_even_with_valid_block_hashes(self):
        data=bytearray(self.f.data)
        data[0]=ord('x')
        index=dict(self.f.index,block_sha256=[sha(data[i:i+MIB]) for i in range(0,len(data),MIB)])
        tree,_,reader=self.tree(data=bytes(data),index=index)
        with self.assertRaisesRegex(ValueError,'NATIVE_HASH_MISMATCH'):
            tree.read('gamedata/start',0,1)
        self.assertTrue(tree.failed)

    def test_metadata_no_payload_and_revocation_on_cache_hit(self):
        read_guard=Mock()
        tree,_,reader=self.tree(guard=read_guard)
        tree.metadata_guard=lambda:None
        tree.filesystem_info()
        reader.assert_not_called()
        tree.verify_open('gamedata/start')
        read_guard.side_effect=ValueError('LEASE_REVOKED')
        with self.assertRaisesRegex(ValueError,'LEASE_REVOKED'):
            tree.read('gamedata/start',0,1)
        self.assertTrue(tree.failed)

    def test_fence_stale_and_journal_revocation(self):
        clock=Mock(return_value=10.)
        journal=Mock()
        fence=Fence(journal,Mock(),interval=60,freshness=1,clock=clock)
        self.addCleanup(fence.close)
        fence.check()
        fence.check(read=True)
        self.assertEqual(journal.call_args.args,(True,))
        clock.return_value=11.
        with self.assertRaisesRegex(ValueError,'PACK_FENCE_REVOKED'):
            fence.check()
        self.assertTrue(fence.faulted())

    def test_background_fault_sticky(self):
        broken=threading.Event()
        def prove():
            if broken.is_set():
                raise ValueError('MOUNT_CHANGED')
        fence=Fence(Mock(),prove,interval=.005)
        self.addCleanup(fence.close)
        broken.set()
        self.assertTrue(fence.revoked.wait(1))
        broken.clear()
        with self.assertRaisesRegex(ValueError,'PACK_FENCE_REVOKED'):
            fence.check()

    def test_journal_denial_sticky(self):
        journal=Mock(side_effect=ValueError('REVOKED'))
        fence=Fence(journal,Mock())
        self.addCleanup(fence.close)
        with self.assertRaisesRegex(ValueError,'REVOKED'):
            fence.check(read=True)
        journal.side_effect=None
        with self.assertRaisesRegex(ValueError,'PACK_FENCE_REVOKED'):
            fence.check()

    def test_pread_partial_and_truncation(self):
        with patch('lib.gaming_pack_pilot.os.pread',side_effect=[b'ab',b'cd']) as read:
            self.assertEqual(pread_exact(4,100,4),b'abcd')
            self.assertEqual(read.call_args.args,(4,2,102))
        with patch('lib.gaming_pack_pilot.os.pread',side_effect=[b'a',b'']):
            with self.assertRaisesRegex(ValueError,'PACK_SHORT'):
                pread_exact(4,100,4)

    def test_local_descriptor_reuse_and_replacement(self):
        f=self.f
        p=f.root/'local.mqpack'
        p.write_bytes(f.data); p.chmod(0o600)
        reader=RangeReader(None,SimpleNamespace(check=f.guard),dict(mode='local'),f.index,f.root)
        self.addCleanup(reader.close)
        self.assertIsNone(reader.fd)
        self.assertEqual(reader(0,5),b'a'*5)
        fd=reader.fd
        self.assertEqual(reader(0,5),b'a'*5)
        self.assertEqual(reader.fd,fd)
        p.rename(f.root/'old')
        p.write_bytes(f.data); p.chmod(0o600)
        with self.assertRaisesRegex(ValueError,'PACK_SOURCE_CHANGED'):
            reader.check_local()

    def test_remote_descriptor_reuse_and_path_fence(self):
        f=self.f
        p=f.root/'pack'; p.write_bytes(f.data)
        stamp=RangeReader.stamp(p.stat())
        calls=[]
        @contextmanager
        def remote_stream(*args):
            calls.append(args)
            with p.open('rb') as stream:
                yield stream
        owner=SimpleNamespace(mount=Path('/remote'),remote_stream=remote_stream,
                              remote_identity=Mock(return_value=stamp),mount_id=lambda fd:'22')
        fenced=SimpleNamespace(check=f.guard,receipts=[None,{'id':'22'}])
        reader=PersistentRangeReader(owner,fenced,dict(mode='remote',slug='smg',
                                     pack_sha256=f.index['pack_sha256'],filename='galaxy.mqpack'),f.index,f.root)
        self.addCleanup(reader.close)
        self.assertEqual(reader(0,5),b'a'*5)
        self.assertEqual(reader(0,5),b'a'*5)
        self.assertEqual(len(calls),1)
        owner.remote_identity.return_value=list(stamp); owner.remote_identity.return_value[1]+=1
        with self.assertRaisesRegex(ValueError,'PACK_SOURCE_CHANGED'):
            reader(0,1)


class PhysicalPack(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('pyfuse3') and Path('/dev/fuse').exists(),
                         'Physical FUSE lab unavailable')
    def test_pack_random_reads_and_write_denial(self):
        import trio
        from lib.gaming_projection import Projection, run_projected
        lab=PackG1()
        lab.setUp()
        self.addCleanup(lab.doCleanups)
        tree,source,reader=lab.tree()
        tree.selection.check=lambda identity: None
        mount=lab.f.root/'mount'
        mount.mkdir(mode=0o700)
        view=Projection(tree,{},scoped_bind=True,kernel_cache=True)
        reader.assert_not_called()
        script="""import pathlib,sys,mmap
p=pathlib.Path(sys.argv[1])
assert (p/'gamedata/zero').read_bytes()==b''
assert (p/'gamedata/start').read_bytes()==b'a'*5
with (p/'gamedata/middle').open('rb') as f:
    expected=f.read()
    with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as mapped:
        assert mapped[:]==expected
    with mmap.mmap(f.fileno(),0,flags=mmap.MAP_SHARED,prot=mmap.PROT_READ) as mapped:
        assert mapped[:]==expected
    try:
        mmap.mmap(f.fileno(),0,flags=mmap.MAP_SHARED,prot=mmap.PROT_WRITE)
    except (OSError,ValueError):
        pass
    else:
        raise AssertionError('writable mmap permitted')
with (p/'gamedata/middle').open('rb') as f:
    f.seek(1048571)
    assert f.read(4)==b'b'*4
try:
    (p/'gamedata/start').open('wb')
except OSError:
    pass
else:
    raise AssertionError('write enabled')
"""
        result=trio.run(lambda:run_projected(view,mount,[sys.executable,'-c',script,str(mount)],timeout=20))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(tree.used,0)


if __name__=='__main__':
    unittest.main()
