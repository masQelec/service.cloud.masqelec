"""Unsigned P3 profiles, synthetic geometry and partial O12 diagnostics."""
import copy
from pathlib import Path
import tempfile
import unittest

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import gaming_squashfs_adaptive as adaptive
import gaming_manager_squashfs_build as gb
import gaming_manager_squashfs_map as sm
import gaming_manager_port_analyzer as pa
import gaming_manager_port_profiler as pf
from test_gm_r07_squashfs_map import fixture, native_port


def synthetic():
    # Abstract map with a short last block. These bytes are NOT an actual image.
    entries=[{"kind":"directory","path":n} for n in ("embedded","gamedata")]
    for path in ("boot.png","intro.txt","movie.mp4","music.ogg","world.bin"):
        entries.append({"kind":"file","path":"gamedata/"+path,"bytes":4096,"sha256":"a"*64})
    port=native_port(entries)
    size=7*sq.BLOCK+4096
    v=gb.verity_geometry(size,"b"*64)
    v.update(tree_sha256="c"*64,root_hash="d"*64)
    report={"schema":"gaming-manager-squashfs-build/1","resource_revision":port["revision"],
            "data_bytes":port["data_bytes"],"files":5,"directories":2,
            "image":{"bytes":size,"sha256":"b"*64,"block_bytes":sq.BLOCK,"blocks":["e"*64]*8},
            "verity":v,"signed":False,"published":False}
    result=pa.analyze(port,report)
    spans={"boot.png":(2*sq.BLOCK,4096),"intro.txt":(2*sq.BLOCK+4096,4096),
           "movie.mp4":(5*sq.BLOCK,4096),"music.ogg":(4*sq.BLOCK,4096),"world.bin":(3*sq.BLOCK,4096)}
    files={}
    for path,(off,length) in spans.items():
        files["gamedata/"+path]={"bytes":4096,"data_extent":{"offset":off,"bytes":length},
                                 "fragment_extent":None,"block_ranges":sm.ranges([(off,length)])}
    mapping={"schema":sm.SCHEMA,"identity":result["identity"],"image_bytes":size,
             "distribution_block_bytes":sq.BLOCK,"resource_hashes_verified":True,
             "metadata_block_ranges":[[0,0],[7,7]],"files":files,
             "startup_candidates":result["startup"]["candidate_paths"],
             "validated":False,"signed":False,"published":False}
    return port,report,mapping


def partial(result,target="Amlogic-ng.arm"):
    binding=copy.deepcopy(result["identity"])
    binding.update(target=target,image_bytes=result["descriptor_draft"]["image"]["bytes"],
                   block_bytes=sq.BLOCK,descriptor_sha256="a"*64,generation="b"*64,
                   manifest_digest="c"*64,profile_revision=4)
    return {"schema":"gaming-runtime-evidence/1","status":"PARTIAL","role":"MASTER",
            "identity":binding,"validated":False,"coverage":{"scheduler_reads":True,"foreground_reads":False},
            "events":[{"kind":"scheduler_read","source":"BACKGROUND","offset_bytes":6*sq.BLOCK}],
            "dropped_events":0,"instrumentation_error":False}


class ProfilerTests(unittest.TestCase):
    def setUp(self):
        self.p,self.r,self.m=synthetic()

    def generate(self,**kwargs):
        return pf.generate(self.p,self.r,self.m,**kwargs)

    def test_safe_and_heuristics_are_separate(self):
        a=self.generate()
        self.assertEqual(native.canonical(a),native.canonical(self.generate()))
        config=a["descriptor_draft"]["profiles"]
        self.assertEqual(set(config),sq.TARGETS)
        for target in config:
            self.assertEqual(config[target]["strategy"],"PRELOAD_FULL")
            self.assertFalse(config[target]["validated"])
            self.assertEqual(dv.plan(self.r["image"]["bytes"],config[target]),(tuple(range(8)),()))
            exp=a["experiments"][target]
            self.assertFalse(exp["eligible_for_signing"])
            self.assertEqual(exp["profile"]["priority_blocks"],[0,7,2])
            self.assertEqual(exp["profile"]["preload_bytes"],2*sq.BLOCK+4096)
            self.assertEqual(exp["profile"]["background_priority_blocks"],[4,5])
            self.assertEqual(dv.plan(self.r["image"]["bytes"],exp["profile"]),
                             ((0,7,2),(4,5,1,3,6)))
        config["Amlogic-ng.arm"]["priority_blocks"].append(1)
        self.assertEqual(config["Amlogic-ne.aarch64"]["priority_blocks"],[])
        self.assertFalse(a["eligible_for_signing"])

    def test_rate_revision_and_v2(self):
        a=self.generate()
        b=self.generate(profile_revision=2,reference_link_bps=8000000)
        self.assertEqual(a["reference_link_bps"],adaptive.REFERENCE_LINK_BPS)
        self.assertEqual(b["experimental_background_cap_bytes_s"],1000000)
        self.assertEqual(b["descriptor_draft"]["profile_revision"],2)
        for key in ("image","verity","port_digest"):
            self.assertEqual(a["descriptor_draft"][key],b["descriptor_draft"][key])
        self.assertEqual(sq.validate(b["descriptor_draft"],self.p),b["descriptor_draft"])
        self.assertTrue(sq.message(b["descriptor_draft"]).startswith(sq.VERITY_DOMAIN))
        self.assertNotEqual(sq.message(a["descriptor_draft"]),sq.message(b["descriptor_draft"]))
        self.assertEqual(self.generate(background_cap_bytes_s=0)["experiments"],{})

    def test_partial_is_diagnostic_and_target_bound(self):
        a=self.generate()
        ng=partial(a)
        ne=partial(a,"Amlogic-ne.aarch64")
        b=self.generate(evidence=[ne,ng,ng])
        self.assertEqual(a["descriptor_draft"],b["descriptor_draft"])
        self.assertEqual(a["experiments"],b["experiments"])
        self.assertEqual(len(b["evidence_diagnostics"]),2)
        self.assertTrue(all(not r["used_for_priorities"] for r in b["evidence_diagnostics"]))
        self.assertEqual(b,self.generate(evidence=[ng,ne]))
        for key,value in (("image_sha256","f"*64),("target","wrong"),("resource_revision","f"*64),
                          ("engine",{}),("block_bytes",1048576)):
            bad=copy.deepcopy(ng);bad["identity"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.generate(evidence=[bad])
        bad=dict(ng,validated=True)
        with self.assertRaises(ValueError):self.generate(evidence=[bad])

    def test_bad_map_and_limits(self):
        for key,value in (("identity",{}),("metadata_block_ranges",[[0,99]]),
                          ("startup_candidates",[]),("resource_hashes_verified",False)):
            bad=dict(self.m,**{key:value})
            with self.subTest(key=key),self.assertRaises(ValueError):pf.generate(self.p,self.r,bad)
        bad=copy.deepcopy(self.m);bad["files"]["gamedata/boot.png"]["block_ranges"]=[[1,1]]
        with self.assertRaises(ValueError):pf.generate(self.p,self.r,bad)
        for rev in (0,True,2**53):
            with self.assertRaises(ValueError):self.generate(profile_revision=rev)
        with self.assertRaises(ValueError):self.generate(background_cap_bytes_s=-1)

    def test_no_hints_and_disk_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);port=fixture(d)
            result=pf.generate_bundle(port,d)
            self.assertEqual(result["experiments"],{})
            self.assertEqual(result["editorial_state"],"GENERATED")
            self.assertEqual(result["descriptor_draft"]["profiles"]["Amlogic-ng.arm"]["strategy"],"PRELOAD_FULL")
            self.assertEqual(result,pf.generate_bundle(port,d))
