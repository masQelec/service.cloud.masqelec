"""Experimental PACK-only fast path; never grant a new IPC capability."""
import hashlib
import threading
import time
from . import native_port_manifest as native
from .gaming_native_tree import VerifiedTree, CHUNK, READ_MAX


class Fence:
    """Check journals synchronously; independently supervise expensive transport proof.

    A missed/failed proof permanently revokes this worker. Payload misses still
    take the original synchronous transport fence in RangeReader.
    """
    def __init__(self, journal, transport, *, interval=.25, freshness=1.0, clock=time.monotonic):
        self.journal, self.transport, self.clock = journal, transport, clock
        self.interval, self.freshness = interval, freshness
        self.stop_event, self.revoked = threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.last = None
        self.metrics = {k:0 for k in ('journal_calls','journal_ns','transport_calls','transport_ns')}
        self._sample()
        self.thread = threading.Thread(target=self._run, daemon=True, name='pack-fence')
        self.thread.start()

    def _time(self, kind, fn):
        start=time.monotonic_ns()
        try:
            return fn()
        finally:
            with self.lock:
                self.metrics[kind+'_calls']+=1
                self.metrics[kind+'_ns']+=time.monotonic_ns()-start

    def _sample(self):
        start=self.clock()
        try:
            self._time('transport', self.transport)
            native.require(self.clock()-start < self.freshness, 'PACK_FENCE_STALE')
            with self.lock:
                self.last=start
        except BaseException:
            self.revoked.set()
            raise

    def _run(self):
        while not self.stop_event.wait(self.interval):
            try:
                self._sample()
            except Exception:
                return

    def faulted(self):
        with self.lock:
            stale=self.last is None or self.clock()-self.last >= self.freshness
        if stale:
            self.revoked.set()
        return self.revoked.is_set()

    def check(self, read=False):
        try:
            native.require(not self.stop_event.is_set() and not self.faulted(), 'PACK_FENCE_REVOKED')
            self._time('journal', lambda: self.journal(read))
            native.require(not self.faulted(), 'PACK_FENCE_REVOKED')
        except Exception:
            self.revoked.set()
            raise

    def close(self):
        self.stop_event.set()
        self.revoked.set()
        self.thread.join(timeout=self.freshness)


class PackTree(VerifiedTree):
    """Authenticate each complete file once, then serve verified immutable blocks.

    Block hashes are pinned by the operator's index digest, and the file SHA256
    remains mandatory before the first byte (including empty-file opens).
    No second anonymous-file cache or payload access at metadata time.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.verified=set()
        self.open_seen=set()
        self.fuse_open_seen=set()
        self.metrics=dict(file_verifications=0,file_verify_ns=0,file_verified_bytes=0,
                          read_calls=0,read_bytes=0,read_ns=0)
        self.info=dict(bytes=sum(r['bytes'] for r in self.files.values()),
                       entries=len(self.files)+len(self.dirs)+1)

    def trace(self,event,name,**fields):
        if self.trace_count >= 512:
            return
        if event=='fuse_open_ok':
            if name in self.fuse_open_seen and fields.get('duration_ns',0)<50_000_000:
                return
            self.fuse_open_seen.add(name)
        super().trace(event,name,**fields)

    def _check(self):
        native.require(not self.failed and not self.closed and not self.stall_fault.is_set(),
                       'NATIVE_RESERVATION_FAULTED')
        try:
            self.source.check()
        except (OSError,ValueError,RuntimeError):
            self.failed=True
            raise

    def _clear(self):
        self.verified.clear()
        super()._clear()

    def _verify(self,name):
        native.require(name in self.files,'NATIVE_RESOURCE_NOT_IN_MANIFEST')
        if name in self.verified:
            return
        row=self.files[name]
        start=time.monotonic_ns()
        digest=hashlib.sha256()
        offset=0
        self.trace('fetch_start',name,size=row['bytes'])
        while offset<row['bytes']:
            self._check()
            data=self.source.read_at(name,offset,min(CHUNK,row['bytes']-offset))
            native.require(len(data)==min(CHUNK,row['bytes']-offset),'NATIVE_SHORT_READ')
            digest.update(data)
            offset+=len(data)
            self._progress()
        native.require(digest.hexdigest()==row['sha256'],'NATIVE_HASH_MISMATCH')
        self._check()
        self.verified.add(name)
        self.metrics['file_verifications']+=1
        self.metrics['file_verified_bytes']+=offset
        self.metrics['file_verify_ns']+=time.monotonic_ns()-start
        self.trace('fetch_ok',name,size=offset,duration_ns=time.monotonic_ns()-start)

    def verify_open(self,name):
        with self._operation():
            if name not in self.open_seen:
                self.open_seen.add(name)
                self.trace('open',name)
            self._verify(name)

    def read(self,name,offset,count):
        start=time.monotonic_ns()
        with self._operation():
            native.require(type(offset) is int and type(count) is int and
                           offset>=0 and 0<=count<=READ_MAX,'NATIVE_READ_RANGE')
            if name not in self.trace_seen and name in self.files:
                self.trace_seen.add(name)
                self.trace('first_read',name,offset=offset,count=count)
            self._verify(name)
            size=self.files[name]['bytes']
            data=self.source.read_at(name,min(offset,size),min(count,max(0,size-offset)))
            self.metrics['read_calls']+=1
            self.metrics['read_bytes']+=len(data)
            self.metrics['read_ns']+=time.monotonic_ns()-start
            return data

    def filesystem_info(self):
        self.check_metadata()
        return dict(self.info)

    def finish_read(self,version,**identity):
        self.selection.check(identity)
        # No cache lock or I/O copy here; final synchronous authorization fence.
        self._check()
