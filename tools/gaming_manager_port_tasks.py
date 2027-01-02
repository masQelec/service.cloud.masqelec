"""R08 local-only queued port operations; no signing, publication or mount changes."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from lib import gaming_runtime_evidence_export as ex
from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq, gaming_squashfs_verity as dv
from gaming_import_transfer import private_dir, record
import gaming_manager_port_analyzer as pa
import gaming_manager_port_profiler as pf
import gaming_manager_port_simulator as sim
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as release
import gaming_manager_port_binding as binding

ACTIONS={"port-profile","port-evidence-cycle","port-galaxy-check","port-import"}
BASE={"dist","public_key","context","descriptor","context_sha256"}
FIELDS={"port-profile":{"port","bundle","report_sha256","port_sha256","reference_link_bps"},
        "port-evidence-cycle":BASE|{"inbox","credentials","pins","pins_sha256"},
        "port-galaxy-check":BASE|{"image","tree"}}
GALAXY_ID="gc-ad2a618c077dfc0c78e4b189167d1b50"
GALAXY_SHA="ce2fc8c7b5a4daf7b3f6b7d169f991ae929fcfc6b21e2a1b194be92da0671f41"
GALAXY_BYTES=3385466880
MAX_INBOX=256
MAX_REQUEST=16384
LEDGER="port-profile-lab-v1"
SCHEMA="gaming-manager-port-task/1"


def local_path(value):
    ex.require(type(value) is str and Path(value).is_absolute() and "\0" not in value,
               "PORT_LOCAL_PATH")
    path=Path(value)
    ex.require(path.resolve(strict=True)==path and
               not path.is_relative_to((Path.home()/"GamingCloud").resolve()),
               "PORT_LOCAL_PATH")
    return path


def validate_request(action, request):
    if action=="port-import":
        from gaming_manager_port_import import validate_request as validate_import
        return validate_import(request)
    ex.require(action in ACTIONS and type(request) is dict and set(request)==FIELDS[action],
               "PORT_REQUEST_FIELDS")
    for key,value in request.items():
        if key=="reference_link_bps":
            ex.require(type(value) is int and 1<=value<=10**10,"PORT_REFERENCE_LINK")
        elif key.endswith("_sha256"):
            ex.require(native.valid_hash(value),"PORT_REPORT_PIN")
        else:
            local_path(value)
    return request


def profile_request(port,bundle,reference):
    port,bundle=Path(port).resolve(strict=True),Path(bundle).resolve(strict=True)
    report=pa.read_json(bundle/"report.json")
    return validate_request("port-profile",{"port":str(port),"bundle":str(bundle),
        "report_sha256":native.sha(native.canonical(report)),
        "port_sha256":native.sha(native.canonical(pa.read_json(port))),"reference_link_bps":reference})


def pinned_request(action,config):
    """Load operator-selected configuration; add exact public trust-file pins."""
    req=dict(config)
    for key in ("context","pins") if action=="port-evidence-cycle" else ("context",):
        path=local_path(req[key])
        raw=ex.private_read(path,1024**2 if key=="pins" else 8192)
        req[key+"_sha256"]=native.sha(raw)
    return validate_request(action,req)


def profile(req):
    port=pa.read_json(req["port"])
    ex.require(native.sha(native.canonical(port))==req["port_sha256"],"PORT_DRAFT_CHANGED")
    native.validate_structure(port)
    bundle=Path(req["bundle"])
    report=pa.read_json(bundle/"report.json")
    ex.require(native.sha(native.canonical(report))==req["report_sha256"],"PORT_REPORT_CHANGED")
    draft=pf.generate_bundle(port,bundle,reference_link_bps=req["reference_link_bps"])
    ex.require(pa.read_json(bundle/"report.json")==report,"PORT_REPORT_CHANGED")
    simulation=sim.simulate(port,draft)
    return {"profile":draft,"simulation":simulation,"status":"GENERATED",
            "image_rebuilt":False}


def base_inputs(req):
    raw=ex.private_read(Path(req["context"]),8192)
    ex.require(native.sha(raw)==req["context_sha256"],"PORT_CONTEXT_CHANGED")
    ctx=ex.decode(raw,8192)
    with Path(req["public_key"]).open("rb") as stream:
        public=stream.read(8193)
    ex.require(len(public)<=8192,"PORT_PUBLIC_KEY")
    native.public_check(public)
    port,descriptor=release.verified_base(Path(req["dist"]),ctx,Path(req["descriptor"]),public)
    return port,descriptor,ctx


def inbox_cycle(store,inbox,keys,pins,port,descriptor,ctx):
    pe.private_dir(inbox)
    # Only complete handoff names. Unrelated or pending files are not consumed.
    paths=[]
    for p in inbox.iterdir():
        if re.fullmatch(r"evidence-[0-9a-f]{64}\.json",p.name):
            paths.append(p)
            ex.require(len(paths)<=MAX_INBOX,"PORT_INBOX_LIMIT")
    imported,existing,rejected=[],[],[]
    for p in sorted(paths):
        try:
            raw=ex.private_read(p,ex.MAX_BYTES)
            eid,_=pe.authenticate(raw,keys,pins)
            ex.require(p.name=="evidence-"+eid+".json","PORT_EVIDENCE_FILENAME")
            r=pe.import_report(store,raw,keys,pins)
            (imported if r["status"]=="IMPORTED" else existing).append(eid)
        except (ValueError,OSError,KeyError,TypeError):
            # Neither arbitrary content nor a credential appears in the report.
            rejected.append(p.name)
    if rejected:
        return {"status":"HOLD_REJECTED_EVIDENCE","imported":imported,"existing":existing,
                "rejected":rejected,"review":None}
    review=release.prepare(store,port,descriptor,ctx,keys,pins)
    return {"status":review["editorial_state"],"imported":imported,"existing":existing,
            "rejected":[],"review":review,"binding_proposal":binding.proposal(port,descriptor,ctx)}


def cycle(req,state):
    port,descriptor,ctx=base_inputs(req)
    credentials=Path(req["credentials"])
    # Do not accept credentials stored in repositories or the job state.
    ex.require(not any(credentials.is_relative_to(p.resolve()) for p in
                       (Path.home()/"GitHub",state,Path(__file__).parents[1])),
               "PORT_CREDENTIAL_LOCATION")
    keys=pe.credentials_map(release.private_json(credentials,65536))
    raw=ex.private_read(Path(req["pins"]),1024**2)
    ex.require(native.sha(raw)==req["pins_sha256"],"PORT_PINS_CHANGED")
    pins=ex.decode(raw,1024**2)
    ex.require(type(pins) is list and 0<len(pins)<=512,"PORT_PINS")
    allowed=release.identities(port,descriptor,ctx)
    ex.require(any({"producer_id":producer,"identity":i} in pins for producer,_ in keys
                   for i in allowed.values()),"PORT_CURRENT_PIN_REQUIRED")
    store=private_dir(state/LEDGER)
    return inbox_cycle(store,Path(req["inbox"]),keys,pins,port,descriptor,ctx)


def galaxy_identity(port,descriptor,ctx):
    ex.require(ctx["game_id"]==GALAXY_ID and port["port_id"]==native.PORT
               and port["revision"]==native.REV and port["variant"]=="RMGE01-r0-s1"
               and descriptor["image"]["sha256"]==GALAXY_SHA
               and descriptor["image"]["bytes"]==GALAXY_BYTES
               and len(descriptor["image"]["blocks"])==808
               and "Amlogic-ng.arm" in descriptor["profiles"],"GALAXY_IMMUTABLE_IDENTITY")


def stamp(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def verify_files(image,tree,descriptor):
    # No rebuild, no loop device, no mount. Same open fds throughout the
    # whole-image verification and the external veritysetup read-only check.
    with os.fdopen(os.open(image,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as data, \
         os.fdopen(os.open(tree,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as hashes:
        i,t=os.fstat(data.fileno()),os.fstat(hashes.fileno())
        d,v=descriptor["image"],descriptor["verity"]
        ex.require(stat.S_ISREG(i.st_mode) and stat.S_ISREG(t.st_mode)
                   and i.st_size==d["bytes"] and t.st_size==v["tree_bytes"],"PORT_VERIFY_SIZE")
        total=hashlib.sha256()
        blocks=[]
        remaining=d["bytes"]
        while remaining:
            chunk=data.read(min(sq.BLOCK,remaining))
            ex.require(bool(chunk),"PORT_VERIFY_IMAGE")
            remaining-=len(chunk)
            total.update(chunk);blocks.append(native.sha(chunk))
        ex.require(not data.read(1),"PORT_VERIFY_IMAGE")
        ex.require(total.hexdigest()==d["sha256"] and blocks==d["blocks"],"PORT_VERIFY_IMAGE")
        total=hashlib.sha256()
        remaining=v["tree_bytes"]
        while remaining:
            chunk=hashes.read(min(1024**2,remaining))
            ex.require(bool(chunk),"PORT_VERIFY_TREE")
            remaining-=len(chunk)
            total.update(chunk)
        ex.require(not hashes.read(1),"PORT_VERIFY_TREE")
        ex.require(total.hexdigest()==v["tree_sha256"],"PORT_VERIFY_TREE")
        data.seek(0);hashes.seek(0)
        fds=(data.fileno(),hashes.fileno())
        subprocess.run(["veritysetup",*dv.options(v),"verify",*(f"/proc/self/fd/{fd}" for fd in fds),
                        v["root_hash"]],pass_fds=fds,check=True,timeout=1800)
        ex.require(stamp(i)==stamp(os.fstat(fds[0]))==stamp(Path(image).stat()) and
                   stamp(t)==stamp(os.fstat(fds[1]))==stamp(Path(tree).stat()),"PORT_VERIFY_CHANGED")
    return {"image_sha256":d["sha256"],"image_bytes":d["bytes"],"blocks":len(blocks),
            "tree_sha256":v["tree_sha256"],"root_hash":v["root_hash"],"verity_verify":"PASS"}


def galaxy(req):
    port,descriptor,ctx=base_inputs(req)
    galaxy_identity(port,descriptor,ctx)
    proof=verify_files(req["image"],req["tree"],descriptor)
    return {"status":"LOCAL_INTEGRITY_PASS","integrity":proof,
            "binding_proposal":binding.proposal(port,descriptor,ctx),
            "image_rebuilt":False,"physical_validation":"HOLD"}


def execute(action,request,state):
    validate_request(action,request)
    result=(profile(request) if action=="port-profile" else
            cycle(request,state) if action=="port-evidence-cycle" else galaxy(request))
    return {"schema":SCHEMA,"action":action,"result":result,"validated":False,
            "eligible_for_signing":False,"signed":False,"published":False,
            "image_rebuilt":False,"catalog_modified":False}


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=sorted(ACTIONS))
    for k in ("state","request","output"):
        p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--request-sha256",required=True)
    a=p.parse_args()
    state=pe.private_dir(local_path(str(a.state)))
    ex.require(not any(state.is_relative_to(p.resolve()) for p in
                       (Path(__file__).parents[1],Path.home()/"GitHub")),"PORT_STATE_LOCATION")
    job=a.output.parent
    ex.require(job.parent==state and re.fullmatch(r"job-[0-9a-f]{32}",job.name)
               and a.output==job/"result" and a.request==job/"port-request.json",
               "PORT_JOB_PATH")
    pe.private_dir(job)
    raw=ex.private_read(a.request,MAX_REQUEST)
    ex.require(native.sha(raw)==a.request_sha256,"PORT_REQUEST_CHANGED")
    request=ex.decode(raw,MAX_REQUEST)
    if a.action=="port-import":
        from gaming_manager_port_import import execute as prepare_import
        prepare_import(request,state,a.output)
        return
    # No existing result is ever overwritten; a new task retries the durable ledger.
    ex.require(not a.output.exists() and not a.output.is_symlink(),"PORT_RESULT_EXISTS")
    print("PORT_TASK="+a.action,flush=True)
    result=execute(a.action,request,state)
    a.output.mkdir(mode=0o700)
    record(a.output,result,"report.json")
    print("PORT_STATUS="+result["result"]["status"],flush=True)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
        # Never log incoming data, keys or arbitrary filesystem contents.
        code=str(exc) if isinstance(exc,ValueError) and re.fullmatch(r"[A-Z0-9_]{1,100}",str(exc)) else type(exc).__name__
        print("PORT_TASK_HOLD="+code,file=sys.stderr)
        sys.exit(1)
