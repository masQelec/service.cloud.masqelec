"""Generic native catalogue interoperability: ephemeral Ed25519 keys only."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lib import gaming_native_registry as reg, native_port_manifest as n
from lib import gaming_navigation as nav, gaming_catalog as c, gaming_native_navigation as nn
from test_gm_r07_port_profiler import synthetic
import gaming_manager_simple_profiles as sp

class Registry(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.key=Path(tmp.name)/"navigation-signing.pem"
        n.openssl("genpkey","-algorithm","ED25519","-out",self.key)
        self.key.chmod(0o600)
        self.public=n.openssl("pkey","-in",self.key,"-pubout")
        for obj,key in ((n,"KEY_SHA"),(nav.r48,"KEY_SHA256")):
            p=patch.object(obj,key,n.sha(self.public));p.start();self.addCleanup(p.stop)
        self.index={"schema":nav.VERSION,"library":nav.LIBRARY,"games":{}}
        raw=c.encode(self.index)
        self.manifest={"schema":nav.VERSION,"library":nav.LIBRARY,"revision":17,
                       "bytes":len(raw),"generation":c.digest(raw)}
        self.resolver=nav.resolver_object(self.manifest,{})
        self.packages={};self.rows={}
        for slug in ("one","two"):
            original,report,_=synthetic()
            port=dict(original,port_id=slug,title=slug,remote_root="ports/"+slug+"/revisions/"+original["revision"])
            gid=nn.game_id(nav.LIBRARY,port["port_id"],port["variant"])
            desc=sp.generate_lab(port,report,sp.empty(),gid)
            self.rows[gid]={"platform":"ports","format":"native","availability":"UNVERIFIED",
                            "resource_revision":port["revision"],"title":slug,"description":"","images":{}}
            self.packages[gid]=(port,reg.seal_descriptor(desc,port,self.key,self.public))

    def compose(self,**kwargs):
        return reg.compose(self.manifest,self.index,self.resolver,{},self.packages,self.rows,1,
                           self.key,self.public,approved=True,**kwargs)

    def verify(self, result, **kwargs):
        obj=result["objects"]
        raw=obj[reg.object_path("registry",result["registry_sha256"])]
        return reg.verify(result["manifest"],result["index"],result["resolver"],result["binding"],raw,
                          lambda path,limit:obj.get(path),self.public,**kwargs)

    def test_multiport_real_crypto_and_no_rom_path(self):
        result=self.compose()
        self.assertEqual(set(self.verify(result)),set(self.packages))
        self.assertEqual(result["resolver"]["paths"],{})
        self.assertFalse(result["published"])
        self.assertEqual(result["manifest"]["revision"],18)
        self.assertEqual(self.verify(result,previous=(1,result["registry_sha256"])),self.verify(result))
        with self.assertRaisesRegex(ValueError,"ROLLBACK"):self.verify(result,previous=(2,"a"*64))
        with self.assertRaisesRegex(ValueError,"ROLLBACK"):self.verify(result,previous=(1,"a"*64))

    def test_tamper_missing_descriptor_and_wrong_index(self):
        result=self.compose()
        key=next(k for k in result["objects"] if "/descriptor-" in k)
        save=result["objects"].pop(key)
        with self.assertRaisesRegex(ValueError,"OBJECT_PIN"):self.verify(result)
        result["objects"][key]=save+b" "
        with self.assertRaisesRegex(ValueError,"OBJECT_PIN"):self.verify(result)
        result["objects"][key]=save
        result["index"]["games"].pop(next(iter(self.rows)))
        with self.assertRaises(ValueError):self.verify(result)

    def test_independent_profiles_and_repack_path(self):
        gid,(port,raw)=next(iter(self.packages.items()))
        desc=reg.authenticate_descriptor(raw,port,self.public)
        desc["profiles"][sp.NG]["background_bytes_s"]=0
        with self.assertRaisesRegex(ValueError,"SPEED"):reg.descriptor(desc,port)
        desc=reg.authenticate_descriptor(raw,port,self.public)
        desc["image"]["path"]="ports/unrelated/"+desc["image"]["sha256"]+"/game.squashfs"
        with self.assertRaisesRegex(ValueError,"IMAGE_ROOT"):reg.draft(nav.LIBRARY,gid,port,self.rows[gid],desc)
        desc=reg.authenticate_descriptor(raw,port,self.public)
        self.assertIsNone(desc["profiles"][sp.NE]["background_bytes_s"])
        desc["profiles"][sp.NG].pop("speed_policy")
        desc["profiles"][sp.NG]["background_bytes_s"]=0
        reg.descriptor(desc,port) # old zero preserved, not reinterpreted

    def test_incremental_preserve_and_explicit_operator(self):
        result=self.compose()
        previous=self.verify(result)
        with self.assertRaisesRegex(ValueError,"OPERATOR"):
            reg.compose(result["manifest"],result["index"],result["resolver"],previous,
                        self.packages,{},2,self.key,self.public)
        gid=next(iter(self.packages))
        port,raw=self.packages[gid]
        desc=reg.authenticate_descriptor(raw,port,self.public)
        desc["profile_revision"]=2
        desc["profiles"][sp.NG]["read_streams"]=2 if desc["profiles"][sp.NG]["read_streams"] !=2 else 1
        packages=dict(self.packages)
        packages[gid]=(port,reg.seal_descriptor(desc,port,self.key,self.public))
        args=(result["manifest"],result["index"],result["resolver"],previous,packages)
        with self.assertRaisesRegex(ValueError,"UNAPPROVED"):
            reg.compose(*args,{},2,self.key,self.public,previous_serial=1,approved=True)
        changed=reg.compose(*args,{gid:self.rows[gid]},2,self.key,self.public,previous_serial=1,approved=True)
        self.assertEqual(changed["manifest"],result["manifest"])
        after=self.verify(changed,previous=(1,result["registry_sha256"]))
        self.assertEqual(after[gid]["descriptor"]["profiles"][sp.NE],previous[gid]["descriptor"]["profiles"][sp.NE])
        other=next(k for k in previous if k!=gid)
        self.assertEqual(after[other],previous[other])
        with self.assertRaisesRegex(ValueError,"TRANSITION_SET"):
            reg.compose(*args[:4],{gid:packages[gid]},{},3,self.key,self.public,previous_serial=2,approved=True)

    def test_historical_image_migrates_without_rebuild(self):
        gid,(port,raw)=next(iter(self.packages.items()))
        desc=reg.authenticate_descriptor(raw,port,self.public)
        desc["image"]["path"]="ports/.masqelec-squashfs-lab/one/"+desc["image"]["sha256"]+"/game.squashfs"
        historical=reg.seal_descriptor(desc,port,self.key,self.public)
        packages=dict(self.packages); packages[gid]=(port,historical)
        with self.assertRaisesRegex(ValueError,"IMAGE_ROOT"):
            reg.compose(self.manifest,self.index,self.resolver,{},packages,self.rows,1,
                        self.key,self.public,approved=True)
        index=dict(self.index,games={gid:self.rows[gid]})
        encoded=c.encode(index)
        manifest=dict(self.manifest,generation=c.digest(encoded),bytes=len(encoded))
        resolver=nav.resolver_object(manifest,{})
        other=next(k for k in packages if k!=gid)
        result=reg.compose(manifest,index,resolver,{gid:{"port":port,"descriptor":desc}},
                           packages,{other:self.rows[other]},1,self.key,self.public,approved=True)
        self.assertEqual(self.verify(result)[gid]["descriptor"],desc)
