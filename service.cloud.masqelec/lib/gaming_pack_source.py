"""Experimental PACK transport; signed whole-file verification remains mandatory."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import io
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from .gaming_pack_index import MIB, require, sha, load_index

DISK_MAX = 512*MIB
RAM_MAX = 128*MIB
KEY = re.compile(r"[0-9a-f]{64}-[0-9]+\.block")


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    s = path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid()
            and stat.S_IMODE(s.st_mode)==0o700, 'PACK_CACHE_DIRECTORY')


def private_file(path, flags=os.O_RDONLY):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid()
                and stat.S_IMODE(s.st_mode)==0o600 and s.st_nlink==1, 'PACK_PRIVATE_FILE')
        return fd
    except BaseException:
        os.close(fd)
        raise


class DiskCache:
    """One bounded private cache across revisions; lock spans the reservation."""
    def __init__(self, path, digest, budget=DISK_MAX, reserve=2*1024**3):
        require(MIB <= budget <= DISK_MAX, 'PACK_DISK_BUDGET')
        self.path, self.digest = Path(path), digest
        self.budget, self.reserve = budget, reserve
        private_dir(self.path)
        self.fd = private_file(self.path/'.lock', os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.rows = OrderedDict()
            for p in self.path.iterdir():
                if p.name == '.lock':
                    continue
                fd = private_file(p)
                try:
                    info = os.fstat(fd)
                finally:
                    os.close(fd)
                if re.fullmatch(r'\.part-[A-Za-z0-9_]+', p.name):
                    p.unlink()
                    continue
                require(KEY.fullmatch(p.name), 'PACK_CACHE_ENTRY')
                if not 0 < info.st_size <= MIB:
                    # A power cut can leave an incomplete disposable block.
                    p.unlink()
                    continue
                self.rows[p.name] = (info.st_mtime_ns, info.st_size)
            self.rows = OrderedDict(sorted(self.rows.items(), key=lambda item:item[1][0]))
            self.used = sum(v[1] for v in self.rows.values())
            self.make_room(0)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def key(self, block):
        return f'{self.digest}-{block}.block'

    def make_room(self, size):
        while self.rows and self.used + size > self.budget:
            key, (_, length) = self.rows.popitem(last=False)
            (self.path/key).unlink()
            self.used -= length

    def get(self, block, expected, length):
        key = self.key(block)
        if key not in self.rows:
            return None
        with os.fdopen(private_file(self.path/key), 'rb') as stream:
            raw = stream.read(MIB+1)
        if len(raw)!=length or sha(raw)!=expected:
            # Never serve damaged bytes. An authenticated remote fetch, not the
            # damaged cache, is the only permitted recovery.
            (self.path/key).unlink()
            self.used-=self.rows.pop(key)[1]
            return None
        os.utime(self.path/key, None, follow_symlinks=False)
        self.rows.move_to_end(key)
        return raw

    def put(self, block, data):
        key = self.key(block)
        if key in self.rows:
            return
        self.make_room(len(data))
        fs = os.statvfs(self.path)
        require(fs.f_bavail*fs.f_frsize >= self.reserve+len(data), 'PACK_CACHE_SPACE')
        fd, tmp = tempfile.mkstemp(prefix='.part-', dir=self.path)
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(data)
                # This is a disposable content cache, not a transaction journal.
                # Close flushes Python's buffer before atomic publication. Every
                # subsequent disk hit is authenticated again against the index;
                # no synchronous device flush is needed on the game read path.
            os.replace(tmp,self.path/key)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self.rows[key]=(time.time_ns(),len(data))
        self.used+=len(data)


class BlockCache:
    def __init__(self,index,reader,budget=RAM_MAX,*,disk=None,workers=2,progress=None):
        require(MIB <= budget <= RAM_MAX and workers in (1,2), 'PACK_BUDGET')
        self.index,self.reader,self.budget=index,reader,budget
        self.blocks=OrderedDict()
        self.used=0
        self.lock=threading.RLock()
        self.failed=False
        self.previous=None
        self.group=4
        self.disk=disk
        self.progress=progress or (lambda:None)
        self.pool=ThreadPoolExecutor(max_workers=workers) if workers==2 else None
        self.metrics=dict(ram_hits=0,disk_hits=0,remote_ranges=0,remote_bytes=0,peak_ram_bytes=0,elapsed_ns=0,block_hash_ns=0,disk_write_ns=0,disk_read_ns=0)

    def close(self):
        if self.pool:
            self.pool.shutdown(wait=True,cancel_futures=True)
        if self.disk:
            self.disk.close()
        self.blocks.clear()
        self.used=0

    def length(self, block):
        return min(MIB,self.index['pack_bytes']-block*MIB)

    def fetch(self,block,count):
        start=block*MIB
        length=min(count*MIB,self.index['pack_bytes']-start)
        # Two independent fenced streams at most; split only larger ranges.
        spans=[(start,length)]
        if self.pool and length>=8*MIB:
            split=(length//(2*MIB))*MIB
            spans=[(start,split),(start+split,length-split)]
        self.metrics['remote_ranges']+=len(spans)
        self.metrics['remote_bytes']+=length
        began=time.monotonic_ns()
        try:
            if len(spans)==2:
                futures=[self.pool.submit(self.reader,o,n) for o,n in spans]
                parts=[f.result() for f in futures]
            else:
                parts=[self.reader(*spans[0])]
            require(all(len(p)==n for p,(_,n) in zip(parts,spans)), 'PACK_SHORT')
            # Verify every block before making any bytes visible.
            verified=[]
            hash_start=time.monotonic_ns()
            for raw in parts:
                for i in range(0,len(raw),MIB):
                    part=raw[i:i+MIB]
                    k=block+len(verified)
                    require(sha(part)==self.index['block_sha256'][k],'PACK_HASH')
                    verified.append((k,part))
            self.metrics['block_hash_ns']+=time.monotonic_ns()-hash_start
            self.progress()
            for k,part in verified:
                if self.disk:
                    started=time.monotonic_ns()
                    try:
                        self.disk.put(k,part)
                    finally:
                        self.metrics['disk_write_ns']+=time.monotonic_ns()-started
                self.insert(k,part)
                self.progress()
        finally:
            self.metrics['elapsed_ns']+=time.monotonic_ns()-began

    def insert(self,k,part):
        old=self.blocks.pop(k,None)
        if old is not None:
            self.used-=len(old)
        while self.blocks and self.used+len(part)>self.budget:
            self.used-=len(self.blocks.popitem(last=False)[1])
        self.blocks[k]=part
        self.used+=len(part)
        self.metrics['peak_ram_bytes']=max(self.metrics['peak_ram_bytes'],self.used)

    def get(self,block):
        if block in self.blocks:
            self.metrics['ram_hits']+=1
        else:
            part=None
            if self.disk:
                started=time.monotonic_ns()
                try:
                    part=self.disk.get(block,self.index['block_sha256'][block],self.length(block))
                finally:
                    self.metrics['disk_read_ns']+=time.monotonic_ns()-started
            if part is not None:
                self.metrics['disk_hits']+=1
                self.insert(block,part)
            else:
                self.group=min(32,self.group*2) if self.previous==block else 4
                count=min(self.group,self.budget//MIB)
                # Avoid redundant download of already cached adjacent blocks.
                for k in range(block+1,min(block+count,len(self.index['block_sha256']))):
                    if k in self.blocks or (self.disk and self.disk.key(k) in self.disk.rows):
                        count=k-block
                        break
                self.fetch(block,count)
                self.previous=block+count
        self.blocks.move_to_end(block)
        return self.blocks[block]

    def read(self,offset,count):
        require(0<=offset<=self.index['pack_bytes'] and 0<=count<=MIB
                and offset+count<=self.index['pack_bytes'],'PACK_RANGE')
        with self.lock:
            require(not self.failed,'PACK_FAULTED')
            try:
                out=bytearray()
                while count:
                    block,inner=divmod(offset,MIB)
                    part=self.get(block)
                    n=min(count,len(part)-inner)
                    require(n>0,'PACK_SHORT')
                    out.extend(part[inner:inner+n]); offset+=n; count-=n
                return bytes(out)
            except BaseException:
                self.failed=True; self.blocks.clear(); self.used=0; raise


class Slice(io.RawIOBase):
    def __init__(self,cache,row):
        self.cache,self.row,self.pos=cache,row,0

    def read(self,size=-1):
        require(0<=size<=MIB,'PACK_READ_LIMIT')
        n=min(size,self.row['bytes']-self.pos)
        data=self.cache.read(self.row['offset']+self.pos,n)
        self.pos+=n
        return data


class PackSource:
    def __init__(self,selection,raw,digest,reader,guard,budget=RAM_MAX,*,disk=None,workers=2,pack_digest=None):
        index=load_index(raw,digest)
        require(pack_digest is None or index['pack_sha256']==pack_digest,'PACK_IDENTITY')
        require(index['resource_revision']==selection.port['revision'],'PACK_REVISION')
        entries=selection.port['entries']
        rows={r['path']:r for r in index['files']}
        require({r['path'] for r in entries if r['kind']=='directory'}==set(index['directories']),'PACK_DIRS')
        require({r['path']:(r['bytes'],r['sha256']) for r in entries if r['kind']=='file'}==
                {p:(r['bytes'],r['sha256']) for p,r in rows.items()},'PACK_FILES')
        self.rows,self.guard=rows,guard
        self.cache=BlockCache(index,reader,budget,disk=disk,workers=workers)

    def close(self):
        try:
            self.cache.close()
        finally:
            close=getattr(self.cache.reader,'close',None)
            if close:
                close()

    def check(self):
        self.guard()
        require(not self.cache.failed,'PACK_FAULTED')
        check=getattr(self.cache.reader,'check_local',None)
        if check:
            check()

    def read_at(self,name,offset,count):
        row=self.rows[name]
        require(0<=offset<=row['bytes'] and 0<=count<=MIB
                and offset+count<=row['bytes'],'PACK_RANGE')
        return self.cache.read(row['offset']+offset,count)

    def verify(self,name,size):
        self.check()
        require(name in self.rows and self.rows[name]['bytes']==size,'PACK_FILE')

    @contextmanager
    def open(self,name,size):
        self.verify(name,size)
        yield Slice(self.cache,self.rows[name])
        self.check()
