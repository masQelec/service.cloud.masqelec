import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from lib import gaming_pack_pilot as pilot, quiesce as q
from lib.gaming_pack_source import BlockCache, DiskCache, PackSource, MIB, sha
from lib.gaming_native_tree import VerifiedTree
from test_gaming_pack_lab import fixture


class PackIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.data,self.index=fixture()
        self.index['directories']=['gamedata','embedded']
        for row in self.index['files']:
            row['path']=row['path'].replace('d/','gamedata/',1)
        entries=[dict(kind='directory',path=p) for p in self.index['directories']]
        entries += [dict(kind='file',**{k:v for k,v in r.items() if k!='offset'}) for r in self.index['files']]
        self.index['resource_revision']=sha(json.dumps(sorted(entries,key=lambda r:r['path']),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode())
        self.raw=json.dumps(self.index).encode()
        entries=[dict(kind='directory',path=p) for p in self.index['directories']]
        entries += [dict(kind='file',**{k:v for k,v in r.items() if k!='offset'}) for r in self.index['files']]
        self.sel=SimpleNamespace(port=dict(revision=self.index['resource_revision'],entries=sorted(entries,key=lambda r:r['path'])),
                                 identity={'port_id':'test'})
        self.guard=Mock()

    def disk(self,budget=2*MIB):
        obj=DiskCache(self.root/'disk',sha(self.raw),budget=budget,reserve=0)
        self.addCleanup(obj.close)
        return obj

    def test_persistence_and_corruption(self):
        reader=Mock(side_effect=lambda o,n:self.data[o:o+n])
        disk=self.disk()
        cache=BlockCache(self.index,reader,budget=MIB,disk=disk)
        self.assertEqual(cache.read(0,5),b'a'*5)
        cache.close()
        disk=self.disk()
        cache=BlockCache(self.index,reader,budget=MIB,disk=disk)
        self.assertEqual(cache.read(0,5),b'a'*5)
        self.assertEqual(reader.call_count,1)
        self.assertEqual(cache.metrics['disk_hits'],1)
        cache.close()
        path=self.root/'disk'/disk.key(0)
        path.write_bytes(b'x'*MIB)
        cache=BlockCache(self.index,reader,budget=MIB,disk=self.disk())
        self.assertEqual(cache.read(0,5),b'a'*5)
        self.assertFalse(cache.failed)
        self.assertEqual(reader.call_count,2)
        self.assertEqual(path.read_bytes(),self.data[:MIB])
        cache.close()

    def test_disposable_cache_no_fsync_and_fail_closed_offline(self):
        reader=Mock(side_effect=lambda o,n:self.data[o:o+n])
        disk=self.disk()
        cache=BlockCache(self.index,reader,budget=MIB,disk=disk)
        with patch('lib.gaming_pack_source.os.fsync',side_effect=AssertionError('sync on read path')):
            self.assertEqual(cache.read(0,5),b'a'*5)
        cache.close()
        path=self.root/'disk'/disk.key(0)
        path.write_bytes(b'bad')
        reader.side_effect=OSError('offline')
        cache=BlockCache(self.index,reader,budget=MIB,disk=self.disk())
        self.addCleanup(cache.close)
        with self.assertRaisesRegex(OSError,'offline'):
            cache.read(0,5)
        self.assertTrue(cache.failed)
        self.assertFalse(path.exists())

    def test_corrupt_cache_cannot_authorize_corrupt_remote(self):
        disk=self.disk()
        disk.put(0,b'x'*MIB)
        reader=Mock(side_effect=lambda o,n:b'x'*n)
        cache=BlockCache(self.index,reader,budget=MIB,disk=disk)
        self.addCleanup(cache.close)
        with self.assertRaisesRegex(ValueError,'PACK_HASH'):
            cache.read(0,5)
        self.assertTrue(cache.failed)
        self.assertEqual(cache.used,0)
        self.assertFalse((disk.path/disk.key(0)).exists())

    def test_empty_block_recovered_after_interrupted_write(self):
        disk=self.disk()
        path=self.root/'disk'/disk.key(0)
        path.touch(mode=0o600)
        disk.close()
        replacement=self.disk()
        self.assertFalse(path.exists())
        self.assertIsNone(replacement.get(0,self.index['block_sha256'][0],MIB))

    def test_global_disk_limit_and_lock(self):
        disk=self.disk()
        with self.assertRaises(BlockingIOError):
            self.disk()
        for k in range(4):
            disk.put(k,b'a'*MIB)
        self.assertEqual(disk.used,2*MIB)
        self.assertEqual(len(list((self.root/'disk').glob('*.block'))),2)

    def test_adaptive_parallel(self):
        data=b'a'*(20*MIB)
        index={'pack_bytes':len(data),'block_sha256':[sha(b'a'*MIB)]*20}
        gate=threading.Barrier(2)
        calls=[]
        def read(o,n):
            calls.append((o,n))
            if o>=4*MIB:
                gate.wait(timeout=3)
            return data[o:o+n]
        cache=BlockCache(index,read,budget=16*MIB)
        self.addCleanup(cache.close)
        self.assertEqual(cache.read(0,1),b'a')
        self.assertEqual(cache.read(4*MIB,1),b'a')
        self.assertEqual(sorted(calls),[(0,4*MIB),(4*MIB,4*MIB),(8*MIB,4*MIB)])
        self.assertLessEqual(cache.metrics['peak_ram_bytes'],16*MIB)

    def test_verified_tree_preserves_file_fence(self):
        # Even an operator-pinned index with valid *block* hashes cannot replace
        # the signed file hash. Metadata access never calls the transport.
        raw=bytearray(self.data); raw[0]=ord('x')
        index=dict(self.index,block_sha256=[sha(raw[i:i+MIB]) for i in range(0,len(raw),MIB)])
        encoded=json.dumps(index).encode()
        reader=Mock(side_effect=lambda o,n:bytes(raw[o:o+n]))
        source=PackSource(self.sel,encoded,sha(encoded),reader,self.guard)
        self.addCleanup(source.close)
        tree=VerifiedTree(self.sel,source,self.root,budget=3*MIB,reserve=MIB)
        self.addCleanup(tree.close)
        self.assertEqual(tree.directories(),('embedded','gamedata'))
        reader.assert_not_called()
        with self.assertRaisesRegex(ValueError,'NATIVE_HASH_MISMATCH'):
            tree.verify_open('gamedata/start')
        self.assertTrue(tree.failed)

    def test_boot_bound_marker_and_local_source(self):
        row=dict(boot='boot',native=self.sel.identity,mode='local',slug='smg',filename='galaxy.mqpack',
                 index_sha256=sha(self.raw),pack_sha256=self.index['pack_sha256'])
        q.write_state(self.root,pilot.MARKER,row)
        self.assertIsNone(pilot.marker(self.root,'other',self.sel.identity))
        self.assertIsNone(pilot.marker(self.root,'boot',{'port_id':'other'}))
        self.assertEqual(pilot.marker(self.root,'boot',self.sel.identity),row)
        profile=self.root/'profile'
        profile.mkdir(mode=0o700)
        base=profile/pilot.PILOT_DIR
        base.mkdir(mode=0o700)
        for name,data in [('index.json',self.raw),('local.mqpack',self.data)]:
            p=base/name; p.write_bytes(data); p.chmod(0o600)
        fenced=SimpleNamespace(check=self.guard)
        source=pilot.source(SimpleNamespace(profile=profile),self.sel,fenced,row,0)
        self.addCleanup(source.close)
        self.assertIsNone(source.cache.disk)
        with source.open('gamedata/start',5) as f:
            self.assertEqual(f.read(5),b'a'*5)
        self.guard.assert_called()
        row['filename']='../bad'
        q.write_state(self.root,pilot.MARKER,row)
        with self.assertRaisesRegex(ValueError,'PACK_PILOT_MARKER'):
            pilot.marker(self.root,'boot',self.sel.identity)

    def test_no_payload_until_read_guard(self):
        reader=Mock()
        source=PackSource(self.sel,self.raw,sha(self.raw),reader,self.guard)
        self.addCleanup(source.close)
        self.guard.side_effect=ValueError('NOT_RUNNING')
        with self.assertRaisesRegex(ValueError,'NOT_RUNNING'):
            with source.open('gamedata/start',5):
                pass
        reader.assert_not_called()

    def test_remote_range_source_fenced_and_change_rejected(self):
        import io
        from contextlib import contextmanager
        row=dict(mode='remote',slug='smg',filename='galaxy.mqpack',pack_sha256=self.index['pack_sha256'])
        identity=[10,20,len(self.data),30,40]
        remote_identity=Mock(return_value=identity)
        received=[]
        @contextmanager
        def stream(path,mid,expected):
            received.append((path,mid,expected))
            yield io.BytesIO(self.data)
        owner=SimpleNamespace(mount=Path('/remote'),remote_identity=remote_identity,remote_stream=stream)
        fenced=SimpleNamespace(check=self.guard,receipts=[None,{'id':'22'}])
        reader=pilot.RangeReader(owner,fenced,row,self.index,self.root)
        self.assertEqual(reader(MIB-2,4),b'aabb')
        self.assertEqual(received[0][1:],('22',identity))
        self.assertEqual(received[0][0],Path('/remote/ports/.masqelec-pack-lab/smg')/row['pack_sha256']/'galaxy.mqpack')
        remote_identity.return_value=[10,21,len(self.data),30,40]
        with self.assertRaisesRegex(ValueError,'PACK_SOURCE_CHANGED'):
            reader(0,1)
        self.guard.side_effect=ValueError('LEASE_REVOKED')
        with self.assertRaisesRegex(ValueError,'LEASE_REVOKED'):
            reader(0,1)
        self.assertEqual(len(received),1)
