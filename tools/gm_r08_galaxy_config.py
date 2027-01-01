"""Derive a private Galaxy review configuration from existing authenticated objects.

No signing or reconstruction. Descriptor pin must come from the approved Cloud
pilot, not from an untrusted export or a digest calculated from the selected file.
"""
import argparse
import os
from pathlib import Path
import stat

from lib import native_port_manifest as native
from lib import gaming_native_catalog as nc, gaming_catalog as c
from lib import gaming_squashfs_manifest as sq
from lib import gaming_runtime_evidence_export as ex
from gaming_ubuntu_stage import GitBaseline, validate_baseline, native_rows
import gaming_manager_port_tasks as tasks
import gaming_manager_port_evidence as pe


def read_regular(path,limit):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        info=os.fstat(stream.fileno())
        ex.require(stat.S_ISREG(info.st_mode) and 0<info.st_size<=limit,"PORT_INPUT_LIMIT")
        raw=stream.read(limit+1)
        ex.require(len(raw)==info.st_size and tasks.stamp(info)==tasks.stamp(os.fstat(stream.fileno()))
                   ==tasks.stamp(path.stat()),"PORT_INPUT_CHANGED")
        return raw


def derive(dist,ref,public_path,descriptor_path,expected_sha,image,tree,output):
    for path in (dist,public_path,descriptor_path,image,tree):
        tasks.local_path(str(path))
    public=read_regular(public_path,8192)
    native.public_check(public)
    baseline=GitBaseline(dist,ref)
    manifest,index,_=validate_baseline(baseline,public)
    raw=c.fetch(baseline,nc.object_path(manifest),nc.LIMIT)
    port=nc.authenticate(raw,manifest,public)["port"]
    ex.require(tasks.GALAXY_ID in native_rows(index),"GALAXY_CATALOG")
    desc=read_regular(descriptor_path,native.LIMIT)
    ex.require(native.valid_hash(expected_sha) and native.sha(desc)==expected_sha,
               "GALAXY_APPROVED_DESCRIPTOR")
    descriptor=sq.authenticate(desc,port,public)
    context={"generation":manifest["generation"],"game_id":tasks.GALAXY_ID,
             "manifest_digest":native.sha(raw),"descriptor_sha256":expected_sha,"catalog_parent":ref}
    tasks.galaxy_identity(port,descriptor,context)
    parent=pe.private_dir(tasks.local_path(str(output.parent)))
    ex.require(output==parent/output.name and not output.is_relative_to(Path(__file__).parents[1].resolve())
               and not output.is_relative_to((Path.home()/"GitHub").resolve()),"PORT_CONFIG_LOCATION")
    output.mkdir(mode=0o700)
    config={"dist":str(dist),"public_key":str(public_path),"context":str(output/"context.json"),
            "descriptor":str(output/"descriptor.json"),"image":str(image),"tree":str(tree)}
    for name,payload in (("context.json",native.canonical(context)),("descriptor.json",desc),
                         ("galaxy-config.json",native.canonical(config))):
        fd=os.open(output/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
    return output/"galaxy-config.json"


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("dist","public-key","descriptor","image","tree","output"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--ref",required=True)
    p.add_argument("--expected-descriptor-sha256",required=True)
    a=p.parse_args()
    print(derive(a.dist,a.ref,a.public_key,a.descriptor,a.expected_descriptor_sha256,
                 a.image,a.tree,a.output))


if __name__=="__main__":
    main()
