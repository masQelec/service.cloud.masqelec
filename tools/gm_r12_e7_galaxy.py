#!/usr/bin/env python3
"""Exact Galaxy E7 profile experiment; local signing only."""
import argparse
import json
import os
from pathlib import Path

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_runtime_evidence_export as ex
from gaming_manager_port_tasks import base_inputs, galaxy_identity, verify_files
from gaming_manager_preferences import signing_directory, pinned_public
from gaming_manager_simple_profiles import NG, DEFAULTS, audit_image, sign_revision, draft

ORIGINAL="f594cb379663328521a98707d0d89b2822e8c03ad3219dd3db1d3a0d6f91b517"
PREVIOUS="9c4485508a30247b225698450d417abb2d21d94b2f4b2ab79a5058a826c3674d"


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("config","previous","image","tree","state","key-directory"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--authorize-local-signature",action="store_true")
    a=p.parse_args()
    req=ex.decode(ex.private_read(a.config,16384),16384)
    req["context_sha256"]=native.sha(ex.private_read(Path(req["context"]),8192))
    port,base,ctx=base_inputs(req)
    galaxy_identity(port,base,ctx)
    native.require(ctx["descriptor_sha256"]==ORIGINAL and base["profile_revision"]==1,"GALAXY_ORIGINAL_PIN")
    public=pinned_public(req["public_key"])
    old_raw=ex.private_read(a.previous,native.LIMIT)
    native.require(native.sha(old_raw)==PREVIOUS,"GALAXY_REV2_PIN")
    old=sq.authenticate(old_raw,port,public)
    native.require(old["profile_revision"]==2 and old["image"]==base["image"] and old["verity"]==base["verity"],"GALAXY_REV2")
    print("SQUASHFS_AUDIT="+json.dumps(audit_image(a.image),sort_keys=True),flush=True)
    print("GALAXY_INTEGRITY="+json.dumps(verify_files(a.image,a.tree,base),sort_keys=True),flush=True)
    previous=base["profiles"][NG]
    values=dict(DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_mib=1024,background_mib_s=4,
                adaptive=True,read_ahead_mib=previous["read_ahead_mib"],
                read_chunk_mib=previous["read_chunk_mib"],read_streams=previous["read_streams"])
    expected=draft(port,base,NG,values,3,preserve_priorities=True)
    expected_cfg=dict(previous,strategy="PRELOAD_PROGRESSIVE",preload_bytes=1073741824,
                      background_bytes_s=4194304,adaptive=True,validated=False)
    native.require(expected["profiles"][NG]==expected_cfg,"GALAXY_UNEXPECTED_PROFILE_DIFF")
    native.require(a.authorize_local_signature,"GALAXY_SIGNATURE_HOLD")
    key=signing_directory(a.key_directory,req["public_key"],(req["dist"],Path.home()/"GamingCloud",Path(__file__).parents[1]))/"navigation-signing.pem"
    folder=a.state/"profiles-e7"/ctx["game_id"]/base["image"]["sha256"]
    folder.mkdir(parents=True,mode=0o700,exist_ok=True)
    path,new,digest=sign_revision(folder,port,base,NG,values,key,public,historical=[a.previous],
                                  preserve_priorities=True)
    native.require(new==dict(expected,profile_revision=new["profile_revision"]),"GALAXY_UNEXPECTED_PROFILE_DIFF")
    print("GALAXY_EXPERIMENTAL_REVISION="+str(new["profile_revision"]))
    print("DESCRIPTOR_SHA256="+digest)
    print("SIGNED_DESCRIPTOR="+str(path))
    print("EXACT_PROFILE_DIFF="+json.dumps({k:[previous[k],v] for k,v in expected_cfg.items() if previous.get(k)!=v},sort_keys=True))
    print("NE_PROFILE_PRESERVED=PASS; IMAGE_AND_VERITY_PRESERVED=PASS; ORIGINAL_DESCRIPTOR_PRESERVED=PASS")
    print("EXPERIMENTAL_SIGNATURE=PASS; PROFILE_PUBLICATION=HOLD; VALIDATED=FALSE")


if __name__=="__main__":
    main()
