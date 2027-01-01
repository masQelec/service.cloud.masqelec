"""On-disk synthetic fixtures and mandatory real-tool Ubuntu acceptance."""
import hashlib
from pathlib import Path
import os
import shutil
import struct
import tempfile
import unittest
import zlib

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
import gaming_manager_squashfs_build as gb
import gaming_manager_squashfs_map as sm

B=131072


def native_port(entries):
    return native.draft({"port_id":"map-port","title":"Synthetic map","variant":"v1","remote_slug":"map",
                         "engine":{"name":"synthetic.aarch64","abi":"aarch64","adapter":"v1","sha256":"a"*64},
                         "runtime_targets":["Amlogic-ng.arm","Amlogic-ne.aarch64"],"entries":entries})


def bundle(directory,port,image,real=False):
    size,digest,blocks=sq.image_index(image)
    tree=directory/"hash.verity"
    if real:
        v=gb.make_verity(image,tree,size,digest,shutil.which("veritysetup"))
    else:
        v=gb.verity_geometry(size,digest)
        tree.write_bytes(bytes(v["tree_bytes"]))
        v.update(root_hash="b"*64,tree_sha256=gb.digest_file(tree))
    report={"schema":"gaming-manager-squashfs-build/1","resource_revision":port["revision"],
            "data_bytes":port["data_bytes"],"files":sum(r["kind"]=="file" for r in port["entries"]),
            "directories":sum(r["kind"]=="directory" for r in port["entries"]),
            "image":{"bytes":size,"sha256":digest,"block_bytes":sq.BLOCK,"blocks":blocks},
            "verity":v,"signed":False,"published":False}
    (directory/"report.json").write_bytes(native.canonical(report))
    (directory/"inventory.json").write_bytes(native.canonical(port["entries"]))


def meta(data, compressed=False):
    raw=zlib.compress(data) if compressed else data
    return struct.pack("<H",len(raw)|(0 if compressed else 0x8000))+raw


def fixture(directory):
    payload=bytearray(96)
    big=b"A"*(sq.BLOCK+4096)
    big_at=len(payload);payload.extend(big)
    fragment=b"helloWORLD"
    f_at=len(payload); fraw=zlib.compress(fragment);payload.extend(fraw)
    compressed=b"Z"*10000
    compressed_at=len(payload); craw=zlib.compress(compressed);payload.extend(craw)
    ino=bytearray()
    def inode(typ,more):
        off=len(ino)
        ino.extend(struct.pack("<4H2I",typ,0o644,0,0,0,off+1)+more)
        return off
    def reg(start,size,frag=sm.INVALID,off=0,words=()):
        return inode(2,struct.pack("<4I",start,frag,off,size)+
                     b"".join(struct.pack("<I",w) for w in words))
    words=[sm.DATA_RAW|B]*(len(big)//B)+[sm.DATA_RAW|(len(big)%B)]
    a=reg(big_at,len(big),words=words)
    b=reg(big_at,len(big),words=words)
    c=reg(0,5,0,0)
    d=reg(0,5,0,5)
    z=reg(compressed_at,len(compressed),words=[len(craw)])
    # Long regular inode with one sparse block; no physical allocation.
    sparse=inode(9,struct.pack("<3Q4I",0,B,B,1,sm.INVALID,0,sm.INVALID)+struct.pack("<I",0))
    def listing(children):
        return struct.pack("<3I",len(children)-1,0,1)+b"".join(
            struct.pack("<4H",ref,0,kind,len(name)-1)+name.encode() for name,ref,kind in children)
    dirs=bytearray()
    def dir_inode(children):
        off=len(dirs)
        listing_bytes=listing(children) if children else b""
        dirs.extend(listing_bytes)
        return inode(1,struct.pack("<IIHHI",0,2,len(listing_bytes)+3,off,1))
    embedded=dir_inode([])
    gamedata=dir_inode([("a.bin",a,2),("b.bin",b,2),("c.txt",c,2),("d.txt",d,2),
                        ("sparse.bin",sparse,2),("z.bin",z,2)])
    root=dir_inode([("embedded",embedded,1),("gamedata",gamedata,1)])
    istart=len(payload);payload.extend(meta(ino,True))
    dstart=len(payload);payload.extend(meta(dirs,True))
    fragmeta=len(payload);payload.extend(meta(struct.pack("<QII",f_at,len(fraw),0)))
    fragtable=len(payload);payload.extend(struct.pack("<Q",fragmeta))
    used=len(payload)
    payload[:96]=struct.pack("<5I6H8Q",0x73717368,9,0,B,1,1,17,0,1,4,0,
                             root,used,sm.ABSENT,sm.ABSENT,istart,dstart,fragtable,sm.ABSENT)
    payload.extend(bytes((-len(payload))%4096))
    image=directory/"game.squashfs";image.write_bytes(payload)
    entries=[{"kind":"directory","path":n} for n in ("embedded","gamedata")]
    for name,value in (("a.bin",big),("b.bin",big),("c.txt",fragment[:5]),("d.txt",fragment[5:]),
                       ("sparse.bin",bytes(B)),("z.bin",compressed)):
        entries.append({"kind":"file","path":"gamedata/"+name,"bytes":len(value),"sha256":native.sha(value)})
    port=native_port(entries)
    bundle(directory,port,image)
    return port


class MappingTests(unittest.TestCase):
    def test_map_boundaries_shared_fragments_and_sparse(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp); port=fixture(d)
            a=sm.map_bundle(port,d)
            self.assertEqual(native.canonical(a),native.canonical(sm.map_bundle(port,d)))
            files=a["files"]
            self.assertEqual(files["gamedata/a.bin"]["block_ranges"],[[0,1]])
            self.assertEqual(files["gamedata/a.bin"],files["gamedata/b.bin"])
            self.assertEqual(a["shared_data_block_ranges"],[[0,1]])
            c=files["gamedata/c.txt"]["fragment_extent"]; e=files["gamedata/d.txt"]["fragment_extent"]
            self.assertEqual(c["offset"],e["offset"])
            self.assertEqual((c["logical_offset"],e["logical_offset"]),(0,5))
            self.assertEqual(files["gamedata/sparse.bin"]["block_ranges"],[])
            self.assertLess(files["gamedata/z.bin"]["data_extent"]["bytes"],10000)
            self.assertEqual(a["metadata_block_ranges"],[[0,1]])
            self.assertFalse(a["validated"])

    def test_corruption_and_wrong_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp); port=fixture(d)
            p=d/"game.squashfs"
            with p.open("r+b") as f:
                f.seek(96);f.write(b"X")
            with self.assertRaisesRegex(ValueError,"IMAGE_HASH"): sm.map_bundle(port,d)
            # Even a locally rewritten report cannot hide wrong logical resources.
            bundle(d,port,p)
            with self.assertRaisesRegex(ValueError,"RESOURCE_HASH"): sm.map_bundle(port,d)

    def test_metadata_cursor_bound_and_ranges(self):
        class F:
            def metadata(self,pos,lower,upper):
                if pos==0:return b"abc",5
                if pos==5:return b"def",10
                raise ValueError("out")
        c=sm.Cursor(F(),0,2,0,10)
        self.assertEqual(c.read(4),b"cdef")
        with self.assertRaises(ValueError):c.read(1)
        self.assertEqual(sm.ranges([(sq.BLOCK-1,2),(2*sq.BLOCK,1)]),[[0,2]])
        with self.assertRaises(ValueError):sm.inflate(zlib.compress(b"x"*8193),8192)

    def test_real_builder_and_fragment_image(self):
        missing=[x for x in ("mksquashfs","unsquashfs","veritysetup") if not shutil.which(x)]
        if missing:
            if os.environ.get("GM_R07_B_REQUIRE_REAL")=="1":self.fail("Missing tools: "+str(missing))
            self.skipTest("Missing tools: "+str(missing))
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp); source=d/"src";source.mkdir()
            (source/"gamedata").mkdir();(source/"embedded").mkdir()
            (source/"gamedata"/"boot.png").write_bytes(hashlib.shake_256(b"P2").digest(sq.BLOCK+123))
            for name in ("b.txt","c.txt","d.txt"):
                (source/"gamedata"/name).write_bytes((name*500).encode())
            (source/"gamedata"/"duplicate.png").write_bytes((source/"gamedata"/"boot.png").read_bytes())
            (source/"embedded"/"empty.dat").touch()
            # Force extended directory inode and multiple metadata pages.
            for i in range(300):
                (source/"embedded"/("resource-%04d-" % i + "x"*80 + ".dat")).write_bytes(b"shared")
            port=native_port(gb.inventory(source))
            first=d/"normal";gb.build(source,first)
            a=sm.map_bundle(port,first)
            self.assertEqual(a["files"]["gamedata/boot.png"]["data_extent"],
                             a["files"]["gamedata/duplicate.png"]["data_extent"])
            frag=d/"fragment";frag.mkdir()
            image=frag/"game.squashfs"
            gb.command([shutil.which("mksquashfs"),source,image,"-noappend","-no-xattrs",
                        "-all-root","-b","131072","-processors","2","-always-use-fragments","-no-progress"])
            bundle(frag,port,image,real=True)
            b=sm.map_bundle(port,frag)
            self.assertIsNotNone(b["files"]["gamedata/b.txt"]["fragment_extent"])
            self.assertEqual(set(a["files"]),set(b["files"]))
            self.assertNotEqual(a["identity"]["image_sha256"],b["identity"]["image_sha256"])
