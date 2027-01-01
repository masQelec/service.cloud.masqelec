"""Synthetic producer tests. Real tools mandatory when GM_R07_B_REQUIRE_REAL=1."""
import copy
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
import gaming_manager_squashfs_build as gb


def fixture(root, reverse=False):
    root.mkdir()
    for name in (("embedded","gamedata") if reverse else ("gamedata","embedded")):
        (root/name).mkdir()
    # Deterministic non-executable data, >1 distribution block.
    payload=hashlib.shake_256(b"GM-R07-B synthetic data").digest(5*1024**2)
    (root/"gamedata"/"resource.dat").write_bytes(b"synthetic-data\0"+payload)
    (root/"gamedata"/".prepared").write_text("synthetic-v1")
    (root/"gamedata"/"empty.dat").touch()
    (root/"embedded"/"localización español.dat").write_bytes(b"synthetic locale")
    for p in root.rglob("*"):
        os.utime(p,(200000 if reverse else 100000,)*2)
    return root


def port(entries):
    return native.draft({"port_id":"synthetic-port","title":"Synthetic port",
        "variant":"synthetic-v1","remote_slug":"synthetic-port",
        "engine":{"name":"synthetic.aarch64","abi":"aarch64","adapter":"synthetic-v1","sha256":"a"*64},
        "runtime_targets":["Amlogic-ng.arm"],"entries":entries})


def descriptor(report, p):
    image=report["image"]
    return {"schema":sq.VERITY_SCHEMA,"port_digest":native.sha(native.canonical(p)),
        "image":{**image,"path":p["remote_root"]+"/"+image["sha256"]+"/game.squashfs"},
        "verity":report["verity"],"profile_revision":1,
        "profiles":{"Amlogic-ng.arm":{"strategy":"PRELOAD_FULL","preload_bytes":image["bytes"],
            "priority_blocks":[],"background_bytes_s":0,"read_ahead_mib":0,"read_chunk_mib":4,
            "read_streams":1,"adaptive":False,"validated":False}}}


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.src=fixture(self.root/"src")

    def test_inventory_order_and_time_normalization(self):
        other=fixture(self.root/"other",True)
        a,b=gb.inventory(self.src),gb.inventory(other)
        self.assertEqual(a,b)
        target=self.root/"stage"
        target.mkdir()
        self.assertEqual(gb.inventory(self.src,target),a)
        self.assertEqual(gb.inventory(target),a)
        for p in target.rglob("*"):
            self.assertEqual(p.stat().st_mtime_ns,0)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o755 if p.is_dir() else 0o644)

    def test_symlink_and_hardlink_rejected(self):
        f=self.src/"gamedata"/"link.dat"
        f.symlink_to(self.src/"gamedata"/"resource.dat")
        with self.assertRaises((ValueError,OSError)): gb.inventory(self.src)
        f.unlink()
        os.link(self.src/"gamedata"/"resource.dat",f)
        with self.assertRaisesRegex(ValueError,"BUILD_FILE_TYPE_OR_MODE"): gb.inventory(self.src)

    def test_special_and_executable_rejected(self):
        f=self.src/"gamedata"/"pipe"
        os.mkfifo(f)
        with self.assertRaisesRegex(ValueError,"BUILD_FILE_TYPE_OR_MODE"): gb.inventory(self.src)
        f.unlink()
        f.write_bytes(b"\x7fELF synthetic")
        with self.assertRaisesRegex(ValueError,"BUILD_EXECUTABLE_OR_PRIVATE_MAGIC"): gb.inventory(self.src)
        f.write_bytes(b"ordinary")
        f.chmod(0o755)
        with self.assertRaisesRegex(ValueError,"BUILD_FILE_TYPE_OR_MODE"): gb.inventory(self.src)

    def test_private_paths_and_collision(self):
        bad=self.src/"gamedata"/"saves"
        bad.mkdir()
        with self.assertRaisesRegex(ValueError,"BUILD_PERSONAL_OR_RUNTIME_PATH"): gb.inventory(self.src)
        bad.rmdir()
        bad=self.src/"gamedata"/"RESOURCE.DAT"
        bad.write_bytes(b"data")
        with self.assertRaisesRegex(ValueError,"NATIVE_COLLISION"): gb.inventory(self.src)

    def test_bad_geometry(self):
        for size in (0,4097,64*1024**3+4096):
            with self.assertRaises(ValueError): gb.verity_geometry(size,"a"*64)
        a=gb.verity_geometry(8192,"a"*64)
        self.assertEqual(a,gb.verity_geometry(8192,"a"*64))
        self.assertNotEqual(a["salt"],gb.verity_geometry(8192,"b"*64)["salt"])
        self.assertEqual(a["tree_bytes"],sq.verity_tree_bytes(2))
        self.assertEqual(a["hash_offset_bytes"],4096)

    def test_output_fences_and_missing_tool(self):
        with self.assertRaisesRegex(ValueError,"BUILD_OUTPUT_INSIDE_SOURCE"):
            gb.build(self.src,self.src/"out")
        dest=self.root/"out"
        dest.mkdir()
        with self.assertRaisesRegex(ValueError,"BUILD_OUTPUT_EXISTS"): gb.build(self.src,dest)
        dest.rmdir()
        with patch("gaming_manager_squashfs_build.shutil.which",return_value=None):
            with self.assertRaisesRegex(ValueError,"BUILD_TOOL_MISSING"): gb.build(self.src,dest)
        self.assertFalse(dest.exists())

    def test_atomic_no_replace(self):
        a,b=self.root/"a",self.root/"b"
        a.mkdir(); b.mkdir()
        with self.assertRaisesRegex(ValueError,"BUILD_OUTPUT_EXISTS"): gb.rename_noreplace(a,b)
        self.assertTrue(a.is_dir()); self.assertTrue(b.is_dir())
        b.rmdir()
        gb.rename_noreplace(a,b)
        self.assertTrue(b.is_dir()); self.assertFalse(a.exists())

    def test_existing_descriptor_profile_revision_compatibility(self):
        entries=gb.inventory(self.src)
        p=port(entries)
        size=8192
        image={"bytes":size,"sha256":"b"*64,"block_bytes":sq.BLOCK,"blocks":["c"*64]}
        v={**gb.verity_geometry(size,image["sha256"]),"root_hash":"d"*64,"tree_sha256":"e"*64}
        body=descriptor({"image":image,"verity":v},p)
        self.assertEqual(sq.validate(body,p),body)
        self.assertEqual(sq.message(body).split(b"\0")[0],sq.VERITY_DOMAIN[:-1])
        new=copy.deepcopy(body)
        new["profile_revision"]=2
        new["profiles"]["Amlogic-ng.arm"]["read_ahead_mib"]=8
        self.assertNotEqual(sq.message(new),sq.message(body))
        self.assertEqual(new["image"],body["image"])
        self.assertEqual(new["verity"],body["verity"])
        self.assertEqual(new["port_digest"],body["port_digest"])
        old=copy.deepcopy(body)
        old["schema"]=sq.SCHEMA
        old.pop("verity")
        self.assertEqual(sq.validate(old,p),old)
        self.assertTrue(sq.message(old).startswith(sq.DOMAIN))
        new["image"]["block_bytes"]=1024**2
        with self.assertRaises(ValueError): sq.validate(new,p)

    def test_unsquashfs_informational_version_exit(self):
        banner="unsquashfs version 4.7.5 (2026/03/01)\ncopyright (C) 2026\n"
        for code in (0, 1, 2):
            with self.subTest(code=code), patch.object(gb,"run_tool",return_value=
                    subprocess.CompletedProcess(["unsquashfs","-version"],code,banner)):
                self.assertEqual(gb.tool_version("unsquashfs",Path("/usr/bin/unsquashfs"),"-version"),
                                 banner.strip())

    def test_version_exception_does_not_weaken_command_failures(self):
        banner="unsquashfs version 4.7.5 (2026/03/01)\n"
        for code, output in ((1,"invalid option"),(2,""),(126,banner),(-9,banner)):
            with self.subTest(code=code), patch.object(gb,"run_tool",return_value=
                    subprocess.CompletedProcess([],code,output)):
                with self.assertRaisesRegex(ValueError,"BUILD_TOOL_FAILED:unsquashfs"):
                    gb.tool_version("unsquashfs",Path("/usr/bin/unsquashfs"),"-version")
        with patch.object(gb,"run_tool",return_value=subprocess.CompletedProcess([],1,banner)):
            for tool, option in (("mksquashfs","-version"),("veritysetup","--version"),
                                 ("unsquashfs","-d")):
                with self.assertRaisesRegex(ValueError,"BUILD_TOOL_FAILED"):
                    gb.tool_version(tool,Path("/usr/bin")/tool,option)
            for args in (["unsquashfs","-d","out","image"],["unsquashfs","-version"],
                         ["mksquashfs","src","image"],["veritysetup","verify","image","tree","root"]):
                with self.assertRaisesRegex(ValueError,"BUILD_TOOL_FAILED"):
                    gb.command(args)

    def test_real_build_repeat_and_corruption(self):
        missing=[x for x in ("mksquashfs","unsquashfs","veritysetup")
                 if not shutil.which(x,path="/usr/bin:/bin:/usr/sbin:/sbin")]
        if missing:
            if os.environ.get("GM_R07_B_REQUIRE_REAL")=="1":
                self.fail("Real tools missing: "+",".join(missing))
            self.skipTest("Real tools missing: "+",".join(missing))
        a,b=self.root/"out-a",self.root/"out-b"
        first=gb.build(self.src,a)
        second=gb.build(fixture(self.root/"other",True),b)
        self.assertEqual(first,second)
        self.assertEqual((a/"game.squashfs").read_bytes(),(b/"game.squashfs").read_bytes())
        self.assertEqual((a/"hash.verity").read_bytes(),(b/"hash.verity").read_bytes())
        self.assertGreater(len(first["image"]["blocks"]),1)
        p=port(native.decode((a/"inventory.json").read_bytes()))
        self.assertEqual(p["revision"],first["resource_revision"])
        body=descriptor(first,p)
        self.assertEqual(sq.validate(body,p),body)
        v=first["verity"]
        bad=self.root/"bad-image"
        shutil.copyfile(a/"game.squashfs",bad)
        with bad.open("r+b") as f:
            f.seek(4096); byte=f.read(1); f.seek(4096); f.write(bytes([byte[0]^1]))
        self.assertNotEqual(gb.digest_file(bad),first["image"]["sha256"])
        tool=first["recipe"]["tools"]["veritysetup"]["path"]
        with self.assertRaisesRegex(ValueError,"BUILD_TOOL_FAILED"):
            gb.command([tool,*dv.options(v),"verify",bad,a/"hash.verity",v["root_hash"]])
        bad_tree=self.root/"bad-tree"
        shutil.copyfile(a/"hash.verity",bad_tree)
        with bad_tree.open("r+b") as f:
            f.seek(4096); byte=f.read(1); f.seek(4096); f.write(bytes([byte[0]^1]))
        with self.assertRaisesRegex(ValueError,"SQUASHFS_TREE_HASH"):
            dv.tree_check(bad_tree,v)
        with self.assertRaisesRegex(ValueError,"BUILD_TOOL_FAILED"):
            gb.command([tool,*dv.options(v),"verify",a/"game.squashfs",bad_tree,v["root_hash"]])
        audit=os.environ.get("GM_R07_B_AUDIT")
        if audit:
            target=Path(audit)
            self.assertTrue(target.is_dir() and not target.is_symlink())
            for name, result in (("synthetic-a",a),("synthetic-b",b)):
                shutil.copytree(result,target/name)
        print("GM_R07_B_REAL_DETERMINISM=PASS")
        print("SQUASHFS_IMAGE_SHA256="+first["image"]["sha256"])
        print("DM_VERITY_TREE_SHA256="+v["tree_sha256"])
        print("DM_VERITY_ROOT_HASH="+v["root_hash"])
        print("DM_VERITY_NEGATIVE=PASS")
