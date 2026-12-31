#!/usr/bin/env python3
"""Synthetic comparative microbenchmark; no real game data, cloud or device."""
import json
import statistics
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import hashlib
from lib.gaming_native_tree import VerifiedTree
from lib.gaming_pack_fast import Fence, PackTree
from lib.gaming_pack_source import PackSource, MIB, sha
from lib.gaming_pack_pilot import RangeReader


def main():
    data=b'a'*MIB+b'b'*MIB
    path='gamedata/a'
    rows=[dict(path='embedded',kind='directory'),dict(path='gamedata',kind='directory'),
          dict(path=path,kind='file',bytes=len(data),sha256=sha(data))]
    revision=sha(json.dumps(rows,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode())
    index=dict(schema='masqelec-pack-experimental/1',compression='none',resource_revision=revision,
        pack_bytes=len(data),pack_sha256=sha(data),block_bytes=MIB,
        block_sha256=[sha(data[i:i+MIB]) for i in range(0,len(data),MIB)],
        directories=['embedded','gamedata'],files=[dict(path=path,offset=0,bytes=len(data),sha256=sha(data))])
    raw=json.dumps(index).encode()
    sel=SimpleNamespace(port=dict(entries=rows,revision=revision),check=lambda identity:None)
    for cls in (VerifiedTree,PackTree):
        counters=dict(journal=0,transport=0)
        def journal(read=True):
            counters['journal']+=1
        def transport():
            counters['transport']+=1
            journal()
            time.sleep(.002)  # simulated transport proof cost, not MASTER measurement
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); local=root/'local.mqpack'
            local.write_bytes(data); local.chmod(0o600)
            fence=Fence(journal,transport) if cls is PackTree else None
            reader=RangeReader(None,SimpleNamespace(check=transport),dict(mode='local'),index,root)
            source=PackSource(sel,raw,sha(raw),reader,
                              (lambda:fence.check(read=True)) if fence else transport,workers=1)
            tree=cls(sel,source,root,read_guard=journal,budget=4*MIB)
            try:
                start=time.monotonic()
                tree.verify_open(path)
                cold_ms=(time.monotonic()-start)*1000
                samples=[]
                started=time.monotonic()
                for n in range(200):
                    off=(n*7919)%(len(data)-4096)
                    a=time.monotonic_ns()
                    assert tree.read(path,off,4096)==data[off:off+4096]
                    tree.finish_read('native-tree/1')
                    samples.append((time.monotonic_ns()-a)/1e6)
                print(json.dumps(dict(mode=cls.__name__,synthetic_transport_delay_ms=2,reads=200,
                    cold_open_ms=round(cold_ms,3),warm_seconds=round(time.monotonic()-started,3),
                    p50_ms=round(statistics.median(samples),3),p95_ms=round(sorted(samples)[189],3),
                    anonymous_cache_bytes=tree.used,**counters,**reader.metrics)))
            finally:
                tree.close(); source.close()
                if fence:
                    fence.close()

if __name__=='__main__':
    main()
