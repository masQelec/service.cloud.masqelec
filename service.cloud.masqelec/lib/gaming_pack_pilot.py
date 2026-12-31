"""Boot-bound private operator opt-in; no changes to catalogue or IPC."""
import json
import os
import re
import threading
import sys
import stat
import time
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



def pread_exact(fd,offset,count):
    """POSIX permits partial reads; never pass a truncated range to the cache."""
    raw=os.pread(fd,count,offset)
    if len(raw)==count:
        return raw
    out=bytearray(raw)
    while raw and len(out)<count:
        raw=os.pread(fd,count-len(out),offset+len(out))
        out.extend(raw)
    require(len(out)==count,'PACK_SHORT')
    return bytes(out)

class RangeReader:
    def __init__(self,owner,fenced,row,index,base):
        self.owner,self.fenced,self.row,self.index,self.base=owner,fenced,row,index,base
        self.identity=None
        self.lock=threading.RLock()
        self.fd=None
        self.metrics=dict(range_calls=0,range_ns=0,range_guard_calls=0,range_guard_ns=0,descriptor_opens=0)

    @staticmethod
    def stamp(s):
        return [s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns]

    def pin(self,identity):
        with self.lock:
            require(identity[2]==self.index['pack_bytes'],'PACK_SIZE')
            if self.identity is None:
                self.identity=identity
            require(self.identity==identity,'PACK_SOURCE_CHANGED')

    def check_local(self):
        if self.row['mode']!='local':
            return
        with self.lock:
            if self.fd is None:
                return
            info=(self.base/'local.mqpack').lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                    and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1
                    and self.stamp(info)==self.identity
                    and self.stamp(os.fstat(self.fd))==self.identity,'PACK_SOURCE_CHANGED')

    def close(self):
        with self.lock:
            if self.fd is not None:
                os.close(self.fd)
                self.fd=None

    def prove(self):
        started=time.monotonic_ns()
        try:
            self.fenced.check()
        finally:
            with self.lock:
                self.metrics['range_guard_calls']+=1
                self.metrics['range_guard_ns']+=time.monotonic_ns()-started

    def __call__(self,offset,count):
        started=time.monotonic_ns()
        try:
            return self._read_range(offset,count)
        finally:
            with self.lock:
                self.metrics['range_calls']+=1
                self.metrics['range_ns']+=time.monotonic_ns()-started

    def _read_range(self,offset,count):
        self.prove()
        if self.row['mode']=='local':
            with self.lock:
                if self.fd is None:
                    self.fd=private_file(self.base/'local.mqpack')
                    self.metrics['descriptor_opens']+=1
                    self.pin(self.stamp(os.fstat(self.fd)))
                self.check_local()
                fd=self.fd
            raw=pread_exact(fd,offset,count)
            self.check_local()
        else:
            path=self.owner.mount/'ports'/'.masqelec-pack-lab'/self.row['slug']/self.row['pack_sha256']/self.row['filename']
            mid=self.fenced.receipts[1]['id']
            identity=self.owner.remote_identity(path,mid)
            self.pin(identity)
            with self.owner.remote_stream(path,mid,identity) as stream:
                stream.seek(offset)
                raw=stream.read(count)
        self.prove()
        require(len(raw)==count,'PACK_SHORT')
        return raw



class PersistentRangeReader(RangeReader):
    """Reuse the original safe openat remote stream, never reopen by absolute path."""
    def __init__(self,*args):
        super().__init__(*args)
        self.context=None

    def close(self):
        try:
            if self.context is not None:
                context=self.context
                self.context=None
                self.fd=None
                context.__exit__(None,None,None)
        finally:
            super().close()

    def _read_range(self,offset,count):
        if self.row['mode']=='local':
            return super()._read_range(offset,count)
        self.prove()
        path=self.owner.mount/'ports'/'.masqelec-pack-lab'/self.row['slug']/self.row['pack_sha256']/self.row['filename']
        mid=self.fenced.receipts[1]['id']
        identity=self.owner.remote_identity(path,mid)
        with self.lock:
            self.pin(identity)
            if self.fd is None:
                context=self.owner.remote_stream(path,mid,identity)
                stream=context.__enter__()
                self.context=context
                self.fd=stream.fileno()
                self.metrics['descriptor_opens']+=1
            fd=self.fd
        require(self.stamp(os.fstat(fd))==identity and self.owner.mount_id(fd)==mid,
                'PACK_SOURCE_CHANGED')
        raw=pread_exact(fd,offset,count)
        require(self.stamp(os.fstat(fd))==identity and self.owner.mount_id(fd)==mid,
                'PACK_SOURCE_CHANGED')
        self.prove()
        require(len(raw)==count,'PACK_SHORT')
        return raw

def source(owner,selected,fenced,row,reserve,*,guard=None):
    base=owner.profile/PILOT_DIR
    private_dir(base)
    with os.fdopen(private_file(base/'index.json'),'rb') as stream:
        raw=stream.read(INDEX_LIMIT+1)
    index=load_index(raw,row['index_sha256'])
    require(index['pack_sha256']==row['pack_sha256'],'PACK_IDENTITY')
    disk=DiskCache(owner.profile/CACHE_DIR,row['index_sha256'],reserve=reserve) if row['mode']=='remote' else None
    try:
        result=PackSource(selected,raw,row['index_sha256'],
                          (PersistentRangeReader if guard else RangeReader)(owner,fenced,row,index,base),
                          guard or fenced.check,
                          disk=disk,pack_digest=row['pack_sha256'])
    except BaseException:
        if disk:
            disk.close()
        raise
    result.mode=row['mode']
    print('MQPACK_MODE='+row['mode'],file=sys.stderr,flush=True)
    return result


def report(source):
    print('MQPACK_METRICS '+json.dumps(dict(source.cache.metrics,mode=source.mode,**source.cache.reader.metrics),sort_keys=True),file=sys.stderr,flush=True)
