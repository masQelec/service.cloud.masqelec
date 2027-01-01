"""Read-only inventory of an already authorized MASTER SquashFS pilot.
No mount, cache repair, signing, restart, or authorization change.
"""
import json
import os
from lib import gaming_editorial, gaming_navigation as nav, gaming_native_navigation as nn
from lib import gaming_runtime_evidence_export as ex, gaming_squashfs_runtime as runtime
from lib import gaming_squashfs_manifest as sq, native_port_manifest as native
from lib import gaming_catalog as c, gaming_port_calibration_platform as platform


def audit(profile, expected_target=None):
    profile=ex.private_profile(profile)
    directory=profile/runtime.DIRECTORY
    ex._private_dir(directory)
    pin_path=directory/runtime.AUTHORIZATION
    pin_raw=ex.private_read(pin_path,8192)
    pin=native.decode(pin_raw)
    target=platform.authorization_target(pin,expected=expected_target)
    # Read the existing signed snapshot directly: Store.read can recover a live
    # activation and navigation_key can create a cached key. Neither is used.
    navdir=profile/nav.DIRECTORY
    ex._private_dir(navdir)
    public_path=navdir/"navigation-public.pem"
    if not os.path.lexists(public_path):
        public_path=profile/"public.pem"
    public=ex.private_read(public_path,8192)
    native.public_check(public)
    view_path=navdir/"view.json"
    view_raw=ex.private_read(view_path,nav.VIEW_LIMIT)
    view=c.decode(view_raw)
    native_raw=native.canonical(view["native"])
    port=nn.verify_parts(view["manifest"],view["index"],view["resolver"],view["binding"],native_raw,public=public)
    ex.require(view["manifest"]["generation"]==pin["generation"] and native.sha(native_raw)==pin["manifest_digest"],
               "IDENTITY_GENERATION")
    file=directory/"descriptor.json"
    raw=ex.private_read(file,native.LIMIT)
    ex.require(native.sha(raw)==pin["descriptor_sha256"],"IDENTITY_DESCRIPTOR")
    descriptor=sq.authenticate(raw,port,public)
    ex.require(descriptor["schema"]==sq.VERITY_SCHEMA,"IDENTITY_V2")
    platform.profile(descriptor,target)
    v=descriptor["verity"]
    tree=directory/"hash.verity"
    data=ex.private_read(tree,v["tree_bytes"])
    ex.require(len(data)==v["tree_bytes"] and native.sha(data)==v["tree_sha256"],"IDENTITY_TREE")
    ex.require(ex.private_read(pin_path,8192)==pin_raw and ex.private_read(view_path,nav.VIEW_LIMIT)==view_raw
               and ex.private_read(file,native.LIMIT)==raw and ex.private_read(tree,v["tree_bytes"])==data,
               "IDENTITY_CHANGED")
    return {"target":target,"generation":pin["generation"],"catalog_revision":view["manifest"]["revision"],
            "manifest_digest":pin["manifest_digest"],"descriptor_sha256":pin["descriptor_sha256"],
            "game_id":nn.game_id(view["manifest"]["library"],port["port_id"],port["variant"]),
            "engine":port["engine"],"resource_revision":port["revision"],"port_digest":descriptor["port_digest"],
            "descriptor_path":str(file),"tree_path":str(tree),"profile_revision":descriptor["profile_revision"],
            "profiles":descriptor["profiles"],"image":{k:v for k,v in descriptor["image"].items() if k!="blocks"},
            "block_count":len(descriptor["image"]["blocks"]),"verity":descriptor["verity"],
            "image_bytes_verified":False,"physical_validation":"HOLD"}


def main():
    try:
        ex.require(os.geteuid()==0 and gaming_editorial.role()=="MASTER","IDENTITY_MASTER")
        print(json.dumps(audit(nav.PROFILE,platform.require_target()),sort_keys=True,separators=(",",":")))
        return 0
    except Exception:
        print("SQUASHFS_IDENTITY=HOLD_INPUTS")
        return 1


if __name__=="__main__":
    raise SystemExit(main())
