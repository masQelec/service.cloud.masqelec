"""Boot-bound private operator opt-in; no changes to catalogue or IPC."""
import json
import os
import re
import threading
from . import quiesce as q
from .gaming_pack_index import INDEX_LIMIT, digest_ok, load_index, require
from .gaming_pack_source import DiskCache, PackSource, private_dir, private_file

MARKER='native-pack-pilot-v1'
PILOT_DIR='native-pack-pilot-v1'
CACHE_DIR='native-pack-block-cache-v1'


def marker(root,boot,identity):
    row=q.read_state(root,MARKER)
    if not boot or row is None or row.get('boot')!=boot or row.get('native')!=identity:
        return None
    require(set(row)=={'boot','native','mode','index_sha256','pack_sha256','slug','filename'}
            and row['mode'] in ('remote','local')
            and digest_ok(row['index_sha256']) and digest_ok(row['pack_sha256'])
            and isinstance(row['slug'],str) and re.fullmatch(r'[a-z0-9-]{1,64}',row['slug'])
            and isinstance(row['filename'],str) and re.fullmatch(r'[a-z0-9-]{1,64}\.mqpack',row['filename']),
            'PACK_PILOT_MARKER')
    return row


class RangeReader:
    def __init__(self,owner,fenced,row,index,base):
        self.owner,self.fenced,self.row,self.index,self.base=owner,fenced,row,index,base
        self.identity=None
        self.lock=threading.Lock()

    @staticmethod
    def stamp(s):
        return [s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns]

    def pin(self,identity):
        with self.lock:
            require(identity[2]==self.index['pack_bytes'],'PACK_SIZE')
            if self.identity is None:
                self.identity=identity
            require(self.identity==identity,'PACK_SOURCE_CHANGED')

    def __call__(self,offset,count):
        self.fenced.check()
        if self.row['mode']=='local':
            with os.fdopen(private_file(self.base/'local.mqpack'),'rb') as stream:
                identity=self.stamp(os.fstat(stream.fileno()))
                self.pin(identity)
                stream.seek(offset)
                raw=stream.read(count)
                require(self.stamp(os.fstat(stream.fileno()))==identity,'PACK_SOURCE_CHANGED')
        else:
            path=self.owner.mount/'ports'/'.masqelec-pack-lab'/self.row['slug']/self.row['pack_sha256']/self.row['filename']
            mid=self.fenced.receipts[1]['id']
            identity=self.owner.remote_identity(path,mid)
            self.pin(identity)
            with self.owner.remote_stream(path,mid,identity) as stream:
                stream.seek(offset)
                raw=stream.read(count)
        self.fenced.check()
        require(len(raw)==count,'PACK_SHORT')
        return raw


def source(owner,selected,fenced,row,reserve):
    base=owner.profile/PILOT_DIR
    private_dir(base)
    with os.fdopen(private_file(base/'index.json'),'rb') as stream:
        raw=stream.read(INDEX_LIMIT+1)
    index=load_index(raw,row['index_sha256'])
    require(index['pack_sha256']==row['pack_sha256'],'PACK_IDENTITY')
    disk=DiskCache(owner.profile/CACHE_DIR,row['index_sha256'],reserve=reserve) if row['mode']=='remote' else None
    try:
        result=PackSource(selected,raw,row['index_sha256'],
                          RangeReader(owner,fenced,row,index,base),fenced.check,
                          disk=disk,pack_digest=row['pack_sha256'])
    except BaseException:
        if disk:
            disk.close()
        raise
    print('MQPACK_MODE='+row['mode'],flush=True)
    return result


def report(source):
    print('MQPACK_METRICS '+json.dumps(source.cache.metrics,sort_keys=True),flush=True)
