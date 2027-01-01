"""P1 pure analysis and offline bundle tests; no actual games or services."""
import copy
from pathlib import Path
import tempfile
import unittest

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
import gaming_manager_squashfs_build as gb
import gaming_manager_port_analyzer as pa


def fixture():
    entries = [{"path": "embedded", "kind": "directory"},
               {"path": "gamedata", "kind": "directory"}]
    for path, content in (("boot.png", b"texture"), ("movie.THP", b"video"),
                          ("music.ogg", b"audio"), ("resources.pak", b"archive"),
                          ("empty.bin", b""), ("mesh.glb", b"model"), ("menu.txt", b"hello")):
        entries.append({"path": "gamedata/"+path, "kind": "file",
                        "bytes": len(content), "sha256": native.sha(content)})
    entries.sort(key=lambda r:r["path"])
    port = native.draft({"port_id":"test-port","title":"Test","variant":"v1","remote_slug":"test",
                         "engine":{"name":"test.aarch64","abi":"aarch64","adapter":"test-v1","sha256":"a"*64},
                         "runtime_targets":["Amlogic-ng.arm","Amlogic-ne.aarch64"],"entries":entries})
    image = b"x"*(sq.BLOCK+4096)
    digest = native.sha(image)
    v = gb.verity_geometry(len(image), digest)
    tree = b"\0"*v["tree_bytes"]
    v.update(tree_sha256=native.sha(tree), root_hash="b"*64)
    report = {"schema":"gaming-manager-squashfs-build/1", "resource_revision":port["revision"],
              "data_bytes":port["data_bytes"],"files":7,"directories":2,
              "image":{"bytes":len(image),"sha256":digest,"block_bytes":sq.BLOCK,
                       "blocks":[native.sha(image[:sq.BLOCK]),native.sha(image[sq.BLOCK:])]},
              "verity":v,"signed":False,"published":False}
    return port,report,image,tree


class AnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.port,self.report,self.image,self.tree=fixture()

    def test_determinism_and_categories(self):
        a=pa.analyze(self.port,self.report)
        b=pa.analyze(copy.deepcopy(self.port),copy.deepcopy(self.report))
        self.assertEqual(native.canonical(a),native.canonical(b))
        self.assertEqual(a["inventory"]["files"],7)
        self.assertEqual(a["inventory"]["empty_files"],1)
        self.assertEqual(sum(r["bytes"] for r in a["inventory"]["categories"].values()),self.port["data_bytes"])
        for k in ("video","audio","texture","archive","text","model","unknown"):
            self.assertEqual(a["inventory"]["categories"][k]["files"],1)
        self.assertEqual(a["startup"]["candidate_paths"],["gamedata/boot.png","gamedata/menu.txt"])
        self.assertIsNone(a["startup"]["physical_priority_blocks"])
        self.assertFalse(a["validated"])

    def test_identity_geometry_network_and_targets(self):
        a=pa.analyze(self.port,self.report)
        self.assertEqual(a["identity"]["image_sha256"],native.sha(self.image))
        self.assertEqual(a["identity"]["port_digest"],native.sha(native.canonical(self.port)))
        self.assertEqual(a["image"]["block_count"],2)
        self.assertEqual(a["image"]["final_block_bytes"],4096)
        self.assertEqual(a["network"]["reference_link_bps"],100000000)
        slow=pa.analyze(self.port,self.report,reference_link_bps=10000000)
        self.assertGreater(slow["network"]["nominal_image_transfer_lower_bound_ms"],
                           a["network"]["nominal_image_transfer_lower_bound_ms"])
        self.assertEqual(set(a["targets"]),sq.TARGETS)
        self.assertTrue(all(x["hardware_validation"]=="PENDING" for x in a["targets"].values()))
        p=copy.deepcopy(self.port); p["runtime_targets"]=["Amlogic-ng.arm"]
        self.assertEqual(set(pa.analyze(p,self.report)["targets"]),{"Amlogic-ng.arm"})

    def test_reject_bad_inputs(self):
        for key,value in (("resource_revision","f"*64),("files",6),("data_bytes",0),
                          ("directories",1),("signed",True),("published",True)):
            r=dict(self.report,**{key:value})
            with self.subTest(key=key),self.assertRaises(ValueError): pa.analyze(self.port,r)
        for key,value in (("bytes",4097),("block_bytes",1024),("sha256","bad"),("blocks",[])):
            r=copy.deepcopy(self.report);r["image"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError): pa.analyze(self.port,r)
        r=copy.deepcopy(self.report);r["verity"]["hash_block_bytes"]=8192
        with self.assertRaises(ValueError): pa.analyze(self.port,r)
        for speed in (0,-1,True,1.2):
            with self.assertRaises(ValueError): pa.analyze(self.port,self.report,reference_link_bps=speed)

    def test_bundle_rechecks_image_tree_and_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            (d/"report.json").write_bytes(native.canonical(self.report))
            (d/"inventory.json").write_bytes(native.canonical(self.port["entries"]))
            (d/"game.squashfs").write_bytes(self.image)
            (d/"hash.verity").write_bytes(self.tree)
            self.assertEqual(pa.analyze_bundle(self.port,d)["bundle_check"],
                             "IMAGE_AND_TREE_HASHES_MATCH_LOCAL_REPORT")
            for name,bad,good in (("game.squashfs",b"z"+self.image[1:],self.image),
                                  ("hash.verity",b"z"+self.tree[1:],self.tree),
                                  ("inventory.json",b"[]",native.canonical(self.port["entries"]))):
                (d/name).write_bytes(bad)
                with self.subTest(name=name),self.assertRaises(ValueError): pa.analyze_bundle(self.port,d)
                (d/name).write_bytes(good)
            (d/"game.squashfs").unlink()
            (d/"game.squashfs").symlink_to(d/"hash.verity")
            with self.assertRaises(ValueError): pa.analyze_bundle(self.port,d)
