#!/usr/bin/env python3
"""Read-only SquashFS 4 resource mapper for the Gaming Manager producer."""
import argparse
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import stat
import struct
import zlib

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
import gaming_manager_squashfs_build as gb
import gaming_manager_port_analyzer as pa

SCHEMA = "gaming-manager-squashfs-map/1"
INVALID = 0xffffffff
ABSENT = 0xffffffffffffffff
META = 8192
DATA_RAW = 1 << 24
REQ = lambda cond, reason: native.require(cond, "SQUASHFS_MAP_" + reason)


def inflate(raw, limit):
    try:
        d = zlib.decompressobj()
        out = d.decompress(raw, limit+1)
        REQ(len(out) <= limit and d.eof and not d.unused_data and not d.unconsumed_tail, "COMPRESSION")
        return out
    except zlib.error as exc:
        raise ValueError("SQUASHFS_MAP_COMPRESSION") from exc


def ranges(extents):
    """Inclusive distribution-block runs, merged without double counting."""
    runs = []
    for start, length in sorted(extents):
        if not length:
            continue
        lo, hi = start//sq.BLOCK, (start+length-1)//sq.BLOCK
        if runs and lo <= runs[-1][1]+1:
            runs[-1][1] = max(hi, runs[-1][1])
        else:
            runs.append([lo,hi])
    return runs


class Cursor:
    def __init__(self, fs, pos, offset, lower, upper):
        self.fs, self.pos, self.offset = fs, pos, offset
        self.lower, self.upper = lower, upper

    def read(self, n):
        out = bytearray()
        while n:
            block, following = self.fs.metadata(self.pos, self.lower, self.upper)
            REQ(0 <= self.offset < len(block), "METADATA_OFFSET")
            take = min(n,len(block)-self.offset)
            out.extend(block[self.offset:self.offset+take])
            n -= take
            self.offset += take
            if self.offset == len(block):
                self.pos, self.offset = following, 0
        return bytes(out)

    def unpack(self, fmt):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))


class SquashFS:
    def __init__(self, stream, size):
        self.stream, self.size = stream, size
        fields = struct.unpack("<5I6H8Q", self.read(0,96))
        (magic,self.inodes,_,self.block,self.fragments,compression,log,_,_,major,minor,
         self.root,self.used,_,_,self.inode_start,self.dir_start,self.frag_start,_) = fields
        REQ(magic==0x73717368 and (major,minor)==(4,0), "FORMAT")
        # Builder and accredited initial images use gzip or uncompressed blocks.
        # Other compressors must be separately qualified, never guessed.
        REQ(compression==1, "UNSUPPORTED_COMPRESSOR")
        REQ(12<=log<=20 and self.block==1<<log and
            96<=self.inode_start<self.dir_start<=self.used<=size<=gb.MAX_IMAGE
            and 1<=self.inodes<=10001 and self.fragments<=10000, "GEOMETRY")
        self.metadata = lru_cache(maxsize=256)(self.metadata)
        self.fragment = lru_cache(maxsize=16)(self.fragment)
        self.seen = set()

    def read(self, offset, length):
        REQ(0<=offset<=self.size and 0<=length<=self.size-offset, "BOUNDS")
        self.stream.seek(offset)
        data = self.stream.read(length)
        REQ(len(data)==length, "SHORT_READ")
        return data

    def metadata(self, pos, lower, upper):
        REQ(lower<=pos and pos+2<=upper, "METADATA_BOUNDS")
        header, = struct.unpack("<H",self.read(pos,2))
        length = header & 0x7fff
        end = pos+2+length
        REQ(0<length<=META and end<=upper, "METADATA_SIZE")
        raw = self.read(pos+2,length)
        out = raw if header & 0x8000 else inflate(raw,META)
        REQ(0<len(out)<=META, "METADATA_SIZE")
        return out,end

    def inode_cursor(self, ref):
        return Cursor(self,self.inode_start+(ref>>16),ref&0xffff,self.inode_start,self.dir_start)

    def data(self, offset, word, limit):
        REQ(word & ~(DATA_RAW | (DATA_RAW-1)) == 0, "DATA_FLAGS")
        length = word & (DATA_RAW-1)
        REQ(0<length<=self.block and 96<=offset and offset+length<=self.inode_start, "DATA_BOUNDS")
        raw = self.read(offset,length)
        plain = raw if word & DATA_RAW else inflate(raw,limit)
        REQ(0<len(plain)<=limit, "DATA_SIZE")
        return plain,length

    def fragment(self, index):
        REQ(0<=index<self.fragments, "FRAGMENT_INDEX")
        page, off = divmod(index*16,META)
        pos = self.frag_start+page*8
        REQ(self.dir_start<=pos and pos+8<=self.used, "FRAGMENT_TABLE")
        pointer, = struct.unpack("<Q",self.read(pos,8))
        REQ(self.dir_start<=pointer<self.frag_start, "FRAGMENT_POINTER")
        c = Cursor(self,pointer,off,self.dir_start,self.frag_start)
        start,word,_ = c.unpack("<QII")
        plain,length = self.data(start,word,self.block)
        return start,length,plain

    def file(self, c, typ, expected):
        if typ==2:
            start,frag,offset,size = c.unpack("<4I")
        else:
            start,size,sparse,nlink,frag,offset,xattr = c.unpack("<3Q4I")
            REQ(nlink==1, "HARDLINK")
        REQ(expected["kind"]=="file" and expected["bytes"]==size, "FILE_SIZE")
        whole, tail = divmod(size,self.block)
        blocks = whole+(bool(tail) if frag==INVALID else 0)
        REQ(frag==INVALID or tail>0, "FRAGMENT_TAIL")
        physical, h, pos = [],hashlib.sha256(),start
        for i in range(blocks):
            word, = c.unpack("<I")
            logical = min(self.block,size-i*self.block)
            if word==0:
                h.update(bytes(logical))
                continue
            plain,length = self.data(pos,word,logical)
            REQ(len(plain)==logical, "DATA_SIZE")
            h.update(plain)
            pos += length
        if pos>start:
            physical.append((start,pos-start))
        data_runs = ranges(physical)
        fragment_extent = None
        if frag!=INVALID:
            fstart,flen,plain = self.fragment(frag)
            REQ(offset+tail<=len(plain), "FRAGMENT_OFFSET")
            h.update(plain[offset:offset+tail])
            fragment_extent = {"offset":fstart,"bytes":flen,"logical_offset":offset,"logical_bytes":tail}
            physical.append((fstart,flen))
        REQ(h.hexdigest()==expected["sha256"], "RESOURCE_HASH")
        return {"bytes":size,"data_extent": {"offset":start,"bytes":pos-start} if pos>start else None,
                "fragment_extent":fragment_extent,"data_blocks":data_runs,"block_ranges":ranges(physical)}

    def walk(self, expected):
        found, files = set(),{}
        def visit(ref,path,depth):
            REQ(depth<=32 and ref not in self.seen and len(self.seen)<self.inodes, "INODE_TREE")
            self.seen.add(ref)
            c=self.inode_cursor(ref)
            typ,_,_,_,_,_=c.unpack("<4H2I")
            row=expected.get(path) if path else {"kind":"directory"}
            REQ(row is not None, "UNEXPECTED_PATH")
            if path:
                REQ(path not in found, "DUPLICATE_PATH")
                found.add(path)
            if typ in (2,9):
                files[path]=self.file(c,typ,row)
                return
            REQ(typ in (1,8) and row["kind"]=="directory", "INODE_TYPE")
            if typ==1:
                start,_,length,offset,_=c.unpack("<IIHHI")
            else:
                _,length,start,_,_,offset,_=c.unpack("<4I2HI")
            REQ(3<=length<=4*1024*1024, "DIRECTORY_SIZE")
            remaining=length-3
            if not remaining:
                return
            d=Cursor(self,self.dir_start+start,offset,self.dir_start,self.used)
            while remaining:
                REQ(remaining>=12, "DIRECTORY_HEADER")
                count,base,_=d.unpack("<3I")
                remaining-=12
                REQ(count<256, "DIRECTORY_COUNT")
                for _ in range(count+1):
                    REQ(remaining>=8, "DIRECTORY_ENTRY")
                    off,_,kind,n=d.unpack("<4H")
                    n+=1
                    REQ(n<=256 and n<=remaining-8 and kind in (1,2,8,9), "DIRECTORY_ENTRY")
                    name=d.read(n).decode("utf-8")
                    remaining-=8+n
                    REQ(name not in ("",".","..") and "/" not in name and "\0" not in name, "NAME")
                    child=path+"/"+name if path else name
                    visit((base<<16)|off,child,depth+1)
        visit(self.root,"",0)
        REQ(found==set(expected) and len(self.seen)==self.inodes, "INVENTORY")
        return files


def map_bundle(port, directory):
    directory=gb.canonical_path(directory)
    REQ(directory.is_dir() and not directory.is_relative_to((Path.home()/"GamingCloud").resolve()), "LOCAL_ONLY")
    report=pa.read_json(directory/"report.json")
    analysis=pa.analyze(port,report)
    REQ(pa.read_json(directory/"inventory.json")==port["entries"], "INVENTORY")
    dv.tree_check(pa.regular(directory/"hash.verity"),report["verity"])
    image=pa.regular(directory/"game.squashfs")
    with os.fdopen(os.open(image,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        info=os.fstat(f.fileno())
        REQ(stat.S_ISREG(info.st_mode) and info.st_size==report["image"]["bytes"], "IMAGE_SIZE")
        # Use the same inode for identification and mapping.
        total=hashlib.sha256()
        hashes=[]
        while chunk:=f.read(sq.BLOCK):
            total.update(chunk)
            hashes.append(native.sha(chunk))
        REQ(total.hexdigest()==report["image"]["sha256"] and hashes==report["image"]["blocks"], "IMAGE_HASH")
        fs=SquashFS(f,info.st_size)
        files=fs.walk({r["path"]:r for r in port["entries"]})
        REQ(gb.signature(info)==gb.signature(os.fstat(f.fileno())) and
            gb.signature(info)==gb.signature(image.stat()), "IMAGE_CHANGED")
    # Shared distribution blocks (including shared fragment or duplicate data);
    # metadata remains a conservative common dependency for all paths.
    counts=[0]*(len(hashes)+1)
    for row in files.values():
        for lo,hi in row["block_ranges"]:
            counts[lo]+=1
            counts[hi+1]-=1
    shared=[]
    running=0
    for i,delta in enumerate(counts[:-1]):
        running+=delta
        if running>1:
            if shared and shared[-1][1]==i-1:
                shared[-1][1]=i
            else:
                shared.append([i,i])
    global_metadata=ranges([(0,96),(fs.inode_start,fs.used-fs.inode_start)])
    return {"schema":SCHEMA,"identity":analysis["identity"],"image_bytes":info.st_size,
            "squashfs_block_bytes":fs.block,"distribution_block_bytes":sq.BLOCK,
            "bytes_used":fs.used,"metadata_block_ranges":global_metadata,
            "metadata_policy":"ALL_FILESYSTEM_METADATA_CONSERVATIVE",
            "shared_data_block_ranges":shared,"files":files,
            "startup_candidates":analysis["startup"]["candidate_paths"],
            "resource_hashes_verified":True,"validated":False,"signed":False,"published":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=Path,required=True)
    p.add_argument("--build-dir",type=Path,required=True)
    args=p.parse_args()
    print(native.canonical(map_bundle(pa.read_json(args.port),args.build_dir)).decode("utf-8"))


if __name__=="__main__":
    main()
