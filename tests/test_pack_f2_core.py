import json
import unittest
from types import SimpleNamespace
from test_gaming_pack_lab import fixture
from lib.gaming_pack_source import PackSource
from lib.gaming_pack_index import sha

class PackCore(unittest.TestCase):
    def make(self, corrupt=False):
        data,index=fixture()
        entries=[dict(kind='directory',path=p) for p in index['directories']]+[dict(kind='file',**{k:v for k,v in r.items() if k!='offset'}) for r in index['files']]
        selection=SimpleNamespace(port=dict(revision=index['resource_revision'],entries=entries))
        raw=json.dumps(index).encode()
        return PackSource(selection,raw,sha(raw),lambda o,n: (b'x'*n if corrupt else data[o:o+n]),lambda:None),data
    def test_reads(self):
        source,data=self.make()
        with source.open('d/start',5) as f:
            self.assertEqual(f.read(5),data[:5]); self.assertEqual(f.read(1),b'')
        with source.open('d/end',6) as f:
            self.assertEqual(f.read(6),data[-6:])
    def test_corruption(self):
        source,_=self.make(True)
        with self.assertRaisesRegex(ValueError,'PACK_HASH'):
            with source.open('d/start',5) as f: f.read(5)
        with self.assertRaisesRegex(ValueError,'PACK_FAULTED'): source.check()
