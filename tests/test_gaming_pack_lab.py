import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import gaming_pack_lab as g


def fixture():
    data = b"a"*g.MIB + b"b"*g.MIB + b"tail"
    rows = []
    offset = 0
    for name, length in (("d/start", 5), ("d/middle", 2*g.MIB-7),
                         ("d/end", 6), ("d/zero", 0)):
        rows.append(dict(path=name, bytes=length, offset=offset,
                         sha256=g.sha(data[offset:offset+length])))
        offset += length
    d = dict(schema="masqelec-pack-experimental/1", compression="none",
             resource_revision="a"*64, pack_bytes=len(data), pack_sha256=g.sha(data),
             block_bytes=g.MIB, block_sha256=[g.sha(data[i:i+g.MIB])
                                             for i in range(0,len(data),g.MIB)],
             directories=["d", "empty"], files=rows)
    entries = ([{"kind":"directory","path":v} for v in d["directories"]] +
               [{"kind":"file",**{k:v for k,v in row.items() if k!="offset"}} for row in rows])
    d["resource_revision"]=g.sha(json.dumps(sorted(entries,key=lambda r:r["path"]),
                     sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())
    return data,d


def validate(d):
    raw = json.dumps(d).encode()
    return g.load_index(raw,g.sha(raw))


class Source:
    def __init__(self,data):
        self.data = data
        self.calls = []
        self.lock = threading.Lock()
    def read(self,offset,size):
        with self.lock:
            self.calls.append((offset,size))
        time.sleep(.025)
        return self.data[offset:offset+size]


class PackTests(unittest.TestCase):
    def setUp(self):
        self.data,self.index = fixture()
        self.index = validate(self.index)

    def test_strict_index(self):
        for change in (
            lambda d: d["files"][0].update(path="../escape"),
            lambda d: d["files"][1].update(offset=1),
            lambda d: d["files"][-1].update(sha256="a"*64),
            lambda d: d["block_sha256"].pop(),
            lambda d: d["directories"].remove("d"),
            lambda d: d["files"][1].update(path=d["files"][0]["path"]),
            lambda d: d["files"][1].update(bytes=True),
            lambda d: d.update(resource_revision="a"*64),
        ):
            d = copy.deepcopy(self.index)
            change(d)
            with self.assertRaises(ValueError):
                validate(d)
        raw=json.dumps(self.index).encode()
        with self.assertRaisesRegex(ValueError,"INDEX_DIGEST"):
            g.load_index(raw,"a"*64)
        raw=b'{"schema":"a","schema":"b"}'
        with self.assertRaisesRegex(ValueError,"DUPLICATE_KEY"):
            g.load_index(raw,g.sha(raw))

    def test_cross_boundary_and_empty(self):
        s=Source(self.data)
        c=g.VerifiedCache(self.index,s,group=1,budget=2)
        self.assertEqual(c.read_file("d/zero"),0)
        self.assertEqual(s.calls,[])
        self.assertEqual(c.read_file("d/end"),6)
        self.assertEqual(len(s.calls),2)
        self.assertEqual(c.read_file("d/end"),6)
        self.assertEqual(len(s.calls),2)
        self.assertEqual(c.stats["hits"],2)

    def test_singleflight(self):
        s=Source(self.data)
        c=g.VerifiedCache(self.index,s,group=1,budget=2)
        gate=threading.Barrier(4)
        def run(_):
            gate.wait()
            return c.get(0)
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(run,range(4)))
        self.assertTrue(all(x==result[0] for x in result))
        self.assertEqual(len(s.calls),1)
        self.assertEqual(c.stats["coalesced"]+c.stats["hits"],3)

    def test_lru(self):
        s=Source(self.data)
        c=g.VerifiedCache(self.index,s,group=1,budget=1)
        c.get(0)
        c.get(g.MIB)
        self.assertLessEqual(c.used,g.MIB)
        self.assertEqual(c.stats["evictions"],1)
        c.get(0)
        self.assertEqual(len(s.calls),3)
        self.assertLessEqual(c.stats["peak_cached_bytes"],g.MIB)

    def test_bad_block_and_short_poison(self):
        for payload,error in ((b"x"+self.data[1:],"BLOCK_HASH"), (b"x","SHORT_RANGE")):
            c=g.VerifiedCache(self.index,Source(payload),group=1,budget=2)
            with self.assertRaisesRegex(ValueError,error):
                c.get(0)
            with self.assertRaisesRegex(ValueError,"CACHE_FAULTED"):
                c.get(g.MIB)
            self.assertEqual(c.used,0)

    def test_prefetch_bound_and_hits(self):
        s=Source(self.data)
        c=g.VerifiedCache(self.index,s,group=1,budget=2)
        with self.assertRaisesRegex(ValueError,"PREFETCH_EXCEEDS_BUDGET"):
            c.prefetch([self.index["files"][0],self.index["files"][2]],2)
        self.assertEqual(s.calls,[])
        c.prefetch([self.index["files"][2]],2)
        self.assertEqual(c.read_file("d/end"),6)
        self.assertEqual(len(s.calls),2)

    def test_real_file_and_replacement(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"pack"
            p.write_bytes(self.data)
            s=g.RangeSource(p,len(self.data))
            try:
                self.assertEqual(s.read(g.MIB,5),b"bbbbb")
                p.rename(p.with_suffix(".old"))
                p.write_bytes(self.data)
                with self.assertRaisesRegex(ValueError,"SOURCE_(CHANGED|REPLACED)"):
                    s.read(0,5)
            finally:
                s.close()


if __name__=="__main__":
    unittest.main()
