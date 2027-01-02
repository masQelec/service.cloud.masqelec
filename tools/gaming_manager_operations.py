"""N21 controlled operations; no publication, no automatic mount changes."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import stat
import sys
import tempfile
import uuid

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_media_store
from lib.gaming_catalog_runtime import read_handoff
from gaming_manager_desktop_model import Library, json_at
from gaming_manager import (ImportRemote, direct_scan, identities, require_stable_mount,
                            safe_output, qualified)
from gaming_import_transfer import validate, fingerprint, execute, private_dir, lock, record
from gaming_remote_qualification import (discover, STATE, MOUNT, JOB, DirectRead,
                                         preflight, probe_prepare, probe_resume)
from gaming_import import canonical_root, separate
from gaming_ubuntu_stage import write_file, validate_baseline, preview_resolver, carried_native, verify_media
from gaming_manager_timing import phase
from gaming_ubuntu_download import pinned_public

EDITABLE = nav.EDITORIAL | {"title", "description"}
SHA = c.SHA

def require(ok, code):
    if not ok:
        raise ValueError(code)

def exact_plan(path, digest):
    doc = c.decode(read_handoff(Path(path).parent, Path(path).name, 64*1024**2))
    require(SHA.fullmatch(digest) and fingerprint(doc)==digest, "PLAN_SHA_CHANGED")
    validate(doc)
    return doc

def automatic_probe(binding, digest, state):
    """Fresh, scoped qualification after explicit import approval.

    A pending probe is journaled before any remote write. Resume only that
    exact account/namespace; a previous PASS is never reused as fresh proof.
    """
    require(SHA.fullmatch(digest), "PLAN_SHA_CHANGED")
    state = private_dir(state)
    with lock(state):
        require_stable_mount(binding)
        report = preflight(binding)
        require(report["inventory_match"], "PROBE_PREFLIGHT_BLOCKED")
        require_stable_mount(binding)
        directory = private_dir(state / digest)
        marker = directory / "auto-probe.json"
        if marker.exists() or marker.is_symlink():
            info = marker.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
                    "AUTO_PROBE_JOURNAL_UNSAFE")
            previous = c.decode(read_handoff(directory, marker.name, 4096))
            require(isinstance(previous, dict) and set(previous) == {"schema", "account", "job", "status"}
                    and previous["schema"] == 1 and previous["account"] == binding.account
                    and isinstance(previous["job"], str) and JOB.fullmatch(previous["job"])
                    and previous["status"] in {"PENDING", "PASS"}, "AUTO_PROBE_JOURNAL_INVALID")
            job = previous["job"]
            if previous["status"] == "PASS":
                qualified(binding, job) # detect reappeared synthetic namespace
            if previous["status"] == "PENDING":
                receipt = state / job / "receipt.json"
                if receipt.exists() or receipt.is_symlink():
                    # Existing resume verifies exact synthetic identities and cleanup.
                    info = receipt.lstat()
                    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
                            "PROBE_RECEIPT_UNSAFE")
                    prior = c.decode(read_handoff(private_dir(state / job), "receipt.json", 4096))
                    require(isinstance(prior, dict) and set(prior) == {"schema", "id", "account", "status"}
                            and prior["schema"] == 1 and prior["id"] == job
                            and prior["account"] == binding.account, "PROBE_RECEIPT_NOT_BOUND")
                    require(probe_resume(binding, job, state, authorized=True) == "PASS",
                            "AUTO_PROBE_FAILED")
                    qualified(binding, job)
                    record(directory, {**previous, "status": "PASS"}, marker.name)
                    if prior.get("status") != "PASS":
                        return job
                else:
                    # Interrupted before the first receipt: prepare checks that
                    # the remote namespace does not already exist.
                    require(probe_prepare(binding, job, state, authorized=True) == "STAGED",
                            "AUTO_PROBE_FAILED")
                    require(probe_resume(binding, job, state, authorized=True) == "PASS",
                            "AUTO_PROBE_FAILED")
                    qualified(binding, job)
                    record(directory, {**previous, "status": "PASS"}, marker.name)
                    return job
        job = uuid.uuid4().hex
        pending = {"schema": 1, "account": binding.account, "job": job, "status": "PENDING"}
        record(directory, pending, marker.name)
        require_stable_mount(binding)
        require(probe_prepare(binding, job, state, authorized=True) == "STAGED", "AUTO_PROBE_FAILED")
        require(probe_resume(binding, job, state, authorized=True) == "PASS", "AUTO_PROBE_FAILED")
        qualified(binding, job)
        record(directory, {**pending, "status": "PASS"}, marker.name)
        return job


def import_plan(path, digest, probe, output):
    doc = exact_plan(path, digest)
    binding = discover()
    require(Path(doc["mount_root"]) == binding.mount, "PLAN_MOUNT_MISMATCH")
    safe_output(output, (binding.mount, Path(doc["source_root"])))
    separate(Path(doc["source_root"]), STATE)
    separate(binding.mount, STATE)
    require(canonical_root(STATE.parent) == STATE.parent, "STATE_PARENT_UNSAFE")
    private_dir(STATE)
    if probe is None:
        print("ONEDRIVE_QUALIFICATION=CHECKING", flush=True)
        with phase("import_qualification"):
            probe = automatic_probe(binding, digest, STATE)
        print("ONEDRIVE_QUALIFICATION=PASS", flush=True)
    else:
        require(JOB.fullmatch(probe), "PROBE_ID_REQUIRED")
    remote = ImportRemote(binding, probe, {row["destination"]:(digest,) for row in doc["files"]}, True)
    with phase("import_transfer_verified"):
        receipt = execute(doc, digest, STATE, remote, authorized=True)
    require(all(row["status"]=="VERIFIED" for row in receipt["files"].values()), "IMPORT_NOT_VERIFIED")
    private_dir(output)
    record(output, receipt)
    return {"verified":len(receipt["files"]), "plan_sha256":digest, "published":False}

def image_data(path):
    from PIL import Image
    # A user-selected local filename is not a catalog-relative handoff path.
    # Preserve the bounded regular-file/no-final-symlink check, while allowing
    # ordinary desktop filenames (including #, colon and accented characters).
    path=Path(path)
    require(path.is_absolute(),"IMAGE_PATH")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode),"IMAGE_NOT_REGULAR")
        raw=stream.read(c.MEDIA_LIMIT+1)
    require(0<len(raw)<=c.MEDIA_LIMIT,"IMAGE_SIZE_LIMIT_8_MIB")
    with Image.open(io.BytesIO(raw)) as im:
        require(im.width*im.height <= 32_000_000 and getattr(im,"n_frames",1)==1, "IMAGE_LIMIT")
        kind = {"PNG":"image/png","JPEG":"image/jpeg","WEBP":"image/webp"}.get(im.format)
        require(kind, "IMAGE_FORMAT")
        im.verify()
    image = {"bytes":len(raw),"sha256":c.digest(raw),"type":kind}
    c.check_media(raw,image)
    return image, raw

def edited_row(row, changes):
    require(isinstance(changes,dict) and set(changes)<=EDITABLE, "EDITORIAL_FIELDS")
    optional = {k:v for k,v in changes.items() if k in nav.EDITORIAL and v is not None}
    for key, value in optional.items():
        require(nav.editorial_fields({key:value})=={key:value}, "EDITORIAL_VALUE:"+key)
    result = dict(row)
    for k,v in changes.items():
        if k in {"title","description"}:
            require(nav.text(v,256 if k=="title" else 4096,empty=k=="description"), "EDITORIAL_TEXT:"+k)
        if v is None:
            require(k in nav.EDITORIAL, "REQUIRED_FIELD")
            result.pop(k,None)
        else:
            result[k]=v
    return result

def copy_media(lib, indexed, output, replacements=None, *, full=True):
    replacements = replacements or {}
    count=0; inherited=[]
    # Only signed baseline descriptors may be reused without rereading bytes
    # for a local editorial preview; the seal still verifies the complete set.
    known={}
    if not full:
        _, previous, _=validate_baseline(lib.baseline,pinned_public_for(lib))
        known=gaming_media_store.descriptors(previous)
    for digest, image in gaming_media_store.descriptors(indexed).items():
        path=c.media_path(image)
        if path in lib.baseline.paths:
            mode,kind,_=lib.baseline.paths[path]
            require(mode=="100644" and kind=="blob","BASELINE_MEDIA_MODE")
            if full or known.get(digest)!=image:
                inherited.append(image)
            if digest in replacements:
                c.check_media(replacements[digest],image)
            continue
        raw=replacements.get(digest)
        if raw is None:
            require(lib.stage is not None,"MEDIA_MISSING")
            raw=read_handoff(lib.stage,path,c.MEDIA_LIMIT)
        write_file(output,path,c.check_media(raw,image))
        count+=1
    verify_media(lib.baseline,inherited)
    return count


def edit_candidate(lib, gid, expected, changes, images, output):
    require(lib.manifest["generation"]==expected, "CANDIDATE_CHANGED")
    require(gid in lib.games and set(images)<=nav.MEDIA,"GAME_OR_IMAGE_INVALID")
    safe_output(output,(MOUNT,lib.baseline.repo,*([lib.stage] if lib.stage else [])))
    row=edited_row(lib.games[gid],changes)
    row["images"]=dict(row["images"])
    replacements={}
    for role, item in images.items():
        require(isinstance(item,dict) and set(item)=={"path","sha256"},"IMAGE_REQUEST")
        image,raw=image_data(item["path"])
        require(image["sha256"]==item["sha256"],"EDIT_IMAGE_CHANGED")
        row["images"][role]=image
        replacements[image["sha256"]]=raw
    return editorial_candidate(lib, expected, {gid:row}, replacements, output, manual_game=gid)


def editorial_candidate(lib, expected, rows, replacements, output, **report_fields):
    require(lib.manifest["generation"]==expected and rows.keys()<=lib.games.keys(),"CANDIDATE_CHANGED")
    safe_output(output,(MOUNT,lib.baseline.repo,*([lib.stage] if lib.stage else [])))
    indexed={"schema":nav.VERSION,"library":nav.LIBRARY,"games":{**lib.games,**rows}}
    raw=c.encode(indexed)
    nav.validate_index(raw)
    old,previous,_=validate_baseline(lib.baseline,pinned_public_for(lib))
    generation=c.digest(raw)
    manifest=dict(old, generation=generation,bytes=len(raw),
                  revision=old["revision"]+int(old["generation"]!=generation))
    resolver=preview_resolver(manifest,indexed,nav.resolver_object(manifest,lib.resolver),previous)
    private_dir(output)
    new_media=copy_media(lib,indexed,output,replacements,full=False)
    mapping_raw=(read_handoff(lib.stage,"mapping.json",32*1024**2) if lib.stage else
                 c.encode({"library":nav.LIBRARY,"generation":old["generation"],"games":{
                     p:{"gc_id":g,"resource_revision":lib.games[g]["resource_revision"]} for g,p in lib.resolver.items()}}))
    for path,payload in ((nav.object_path(manifest),raw),(nav.resolver_path(manifest),c.encode(resolver)),
                         ("candidate.json",c.encode(manifest)),("mapping.json",mapping_raw)):
        write_file(output,path,payload)
    report={"baseline":old,"candidate":manifest,"signed":False,"published":False,
            "new_media":new_media,"previous_generation":expected,**report_fields}
    write_file(output,"report.json",c.encode(report))
    return report

def pinned_public_for(lib):
    # Library.load has already verified the pinned key. Keep it explicitly
    # attached only within the operations entry point, not inside artifacts.
    return lib.public

def signed_commit(lib, expected, keys, output, scanner):
    """Generic local commit, no ref change, no push. Compare all live identities."""
    require(lib.stage is not None and lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    baseline=lib.baseline
    public=pinned_public_for(lib)
    old,previous,_=validate_baseline(baseline,public)
    m=lib.manifest
    require(m["revision"]==old["revision"]+1,"NOT_A_NEW_GENERATION")
    # Fail on the actual key location/permissions before an expensive remote
    # inventory. The signature itself still proves the existing pinned pair.
    keys=Path(keys).resolve(strict=True)
    require(keys.is_dir(),"SIGNING_KEY_DIRECTORY_REQUIRED")
    private_dir(keys)
    require(not any(keys.is_relative_to(Path(root).resolve()) for root in
                    (baseline.repo,lib.stage,output,MOUNT,Path(__file__).parents[1])),"KEY_LOCATION_UNSAFE")
    from lib.gaming_storage import read_private
    read_private(keys / "navigation-signing.pem")
    safe_output(output,(baseline.repo,lib.stage,MOUNT,keys))
    wanted={gid:(path,lib.games[gid]["resource_revision"]) for gid,path in lib.resolver.items()}
    with phase("seal_inventory"):
        require(identities(scanner())==wanted,"LIVE_RESOURCES_CHANGED")
    private_dir(output)
    indexed={"schema":nav.VERSION,"library":nav.LIBRARY,"games":lib.games}
    raw=c.encode(indexed)
    nav.validate_index(raw)
    require(all(nav.editorial_fields(row)=={k:row[k] for k in nav.EDITORIAL if k in row} for row in lib.games.values()),"EDITORIAL_FIELDS_INVALID")
    c.checked_bytes(raw,m["bytes"],m["generation"],nav.LIMIT)
    resolver=preview_resolver(m,indexed,nav.resolver_object(m,lib.resolver),previous)
    with phase("seal_media"):
        fresh=copy_media(lib,indexed,output)
    binding=nav.sign_binding(m,resolver,keys,public_key=public)
    nav.authenticate_binding(m,resolver,binding,public_key=public)
    payloads={nav.object_path(m):raw,nav.resolver_path(m):c.encode(resolver),
              nav.binding_path(m):c.encode(binding),nav.MANIFEST:c.encode(m)}
    payloads.update(carried_native(baseline,old,previous,m,indexed,resolver,binding,keys,public))
    for path, data in payloads.items():
        write_file(output,path,data)
    media={c.media_path(image):image for image in gaming_media_store.descriptors(indexed).values()
           if c.media_path(image) not in baseline.paths}
    paths=set(payloads)|set(media)
    with tempfile.TemporaryDirectory() as tmp:
        env=dict(os.environ,GIT_INDEX_FILE=str(Path(tmp)/"index"))
        def git(*args,input=None):
            return subprocess.check_output(["git","-C",str(baseline.repo),*args],input=input,env=env,stderr=subprocess.DEVNULL,timeout=180)
        git("read-tree",baseline.ref)
        entries=bytearray()
        for path in sorted(paths):
            data=payloads[path] if path in payloads else c.check_media(read_handoff(output,path,c.MEDIA_LIMIT),media[path])
            existing=baseline.read(path,max(len(data),1)) if path in baseline.paths and path!=nav.MANIFEST else None
            if existing is not None and path!=nav.MANIFEST:
                require(existing==data,"IMMUTABLE_OBJECT_CONFLICT")
                continue
            oid=git("hash-object","-w","--stdin",input=data).strip()
            entries+=b"100644 "+oid+b"\t"+path.encode()+b"\0"
        git("update-index","-z","--index-info",input=bytes(entries))
        tree=git("write-tree").decode().strip()
        commit=git("commit-tree",tree,"-p",baseline.ref,"-m",f"Gaming navigation revision {m['revision']}").decode().strip()
        changes={x.decode() for x in git("diff-tree","--no-commit-id","--name-only","-r","-z",baseline.ref,commit).split(b"\0") if x}
        require(nav.MANIFEST in changes and changes<=paths,"COMMIT_PATHS")
        require(git("rev-parse",commit+"^").decode().strip()==baseline.ref,"COMMIT_PARENT")
    from gaming_ubuntu_stage import GitBaseline
    check,_,_=validate_baseline(GitBaseline(baseline.repo,commit),public)
    require(check==m,"SIGNED_COMMIT_VERIFY")
    subprocess.check_output(["git","-C",str(baseline.repo),"update-ref",
                             "refs/masqelec/gaming-candidates/"+commit,commit],stderr=subprocess.DEVNULL,timeout=30)
    report={"commit":commit,"parent":baseline.ref,"candidate":m,"new_media":fresh,
            "files_changed":len(changes),"signed":True,"published":False}
    write_file(output,"report.json",c.encode(report))
    return report

WORKER_FILES = {
    "gamingcloud-worker.py":"b901ffd899fe3abb95e57ec19d1792ab35346b4112647f446134ee0497460b37",
    "gamingcloud-planner.py":"28daf3b7dd0a305e9dee1f103938f119537666e910d131ac00d1a07d37960432",
    "prepare-skyscraper-editorial.py":"baf66fd7878aa1cc3e0a086096a346b00dd5c6833da3d92b59c5443c7eefc64b",
}

def scrape_new(lib, expected, worker, limit, platform, output, database=None):
    require(lib.stage is not None and lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    require(1<=limit<=100 and (platform is None or nav.PLATFORM.fullmatch(platform)),"SCRAPE_LIMIT")
    _, historical, _ = validate_baseline(lib.baseline,pinned_public_for(lib))
    eligible=sorted(gid for gid,row in lib.games.items() if gid in lib.resolver and gid not in historical["games"]
                    and not row["images"] and not any(k in row for k in nav.EDITORIAL))
    require(eligible,"NO_NEW_UNEDITED_GAMES")
    from gaming_manager_editorial_db import worker_base
    base=worker_base(database)
    runs=base/"state/worker-runs"
    worker=Path(worker).resolve(strict=True)
    require(worker.name=="gamingcloud-worker.py","WORKER_PATH")
    binding=discover()
    require_stable_mount(binding)
    safe_output(output,(binding.mount,base,lib.stage,lib.baseline.repo,worker.parent))
    private_dir(output)
    private_dir(STATE)
    # Snapshot exact verified tools and mapping, then let the existing worker
    # acquire its own shared writer lease and enforce the ROM revision fences.
    tools=private_dir(output/"worker-tools")
    for name,digest in WORKER_FILES.items():
        raw=read_handoff(worker.parent,name,1024**2)
        require(c.digest(raw)==digest,"WORKER_SOURCE_PIN")
        write_file(tools,name,raw)
    mapping=read_handoff(lib.stage,"mapping.json",32*1024**2)
    require(c.decode(mapping)["games"]=={path:{"gc_id":gid,"resource_revision":lib.games[gid]["resource_revision"]}
                    for gid,path in lib.resolver.items()},"MAPPING_CHANGED")
    write_file(output,"mapping.json",mapping)
    eligible_raw=c.encode(eligible)
    write_file(output,"eligible.json",eligible_raw)
    before=set(runs.glob("run-*"))
    cmd=[sys.executable,str(tools/worker.name),"--base",str(base),"--rom-root",str(binding.mount/"roms"),
         "--ubuntu-mapping",str(output/"mapping.json"),"--mapping-sha256",c.digest(mapping),
         "--new-only","--eligible-new",str(output/"eligible.json"),"--eligible-sha256",c.digest(eligible_raw),"--limit",str(limit)]
    if platform: cmd.extend(["--platform",platform])
    # Provider stderr may contain credentials, keep private; never show raw logs.
    with (output/"worker.log").open("xb") as log:
        proc=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=False)
    require_stable_mount(binding)
    batches=[]
    for run in sorted(set(runs.glob("run-*"))-before):
        if (run/"receipt.json").is_file():
            for batch in sorted((run/"c13").glob("*")):
                if SHA.fullmatch(batch.name) and (batch/"editorial.json").is_file():
                    batches.append(str(batch))
    report={"new_only":True,"returncode":proc.returncode,"batches":batches,
            "database":str(base/"state/editorial.sqlite3"),"published":False}
    write_file(output,"report.json",c.encode(report))
    # REVIEW must not be presented as complete, even if some C13 receipts exist.
    print(json.dumps(report,indent=2),flush=True)
    if proc.returncode:
        with (output/"worker.log").open("rb") as f:
            f.seek(max(0,os.fstat(f.fileno()).st_size-32768))
            if b"WORKER_BLOCKED=ValueError: GamingCloud mount changed" in f.read().splitlines():
                raise ValueError("SCRAPER_MOUNT_IDENTITY_CHANGED")
    require(proc.returncode==0,"SCRAPER_REVIEW_REQUIRED")
    return report

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    imp=sub.add_parser("import")
    for x in ("plan","output"): imp.add_argument("--"+x,type=Path,required=True)
    imp.add_argument("--sha256",required=True)
    imp.add_argument("--probe",help=argparse.SUPPRESS) # legacy queued commands
    imp.add_argument("--authorize-import",action="store_true",required=True)
    imp.add_argument("--confirm-exclusive-account-writer",action="store_true",required=True)
    for action in ("edit","seal","scrape","scrape-one","scrape-repair","withdraw-plan"):
        cmd=sub.add_parser(action)
        for x in ("dist","public-key","output"): cmd.add_argument("--"+x,type=Path,required=True)
        cmd.add_argument("--stage",type=Path,required=action not in {"edit","scrape-one","scrape-repair"})
        for x in ("ref","generation"): cmd.add_argument("--"+x,required=True)
        if action=="edit":
            cmd.add_argument("--request",type=Path,required=True)
            cmd.add_argument("--request-sha256",required=True)
        elif action=="seal":
            cmd.add_argument("--key-directory",type=Path,required=True)
            cmd.add_argument("--authorize-sign",action="store_true",required=True)
        elif action=="withdraw-plan":
            cmd.add_argument("--games",required=True)
        elif action=="scrape-repair":
            cmd.add_argument("--worker",type=Path,required=True)
            cmd.add_argument("--database",type=Path,required=True)
            cmd.add_argument("--provider",required=True)
            cmd.add_argument("--native-platform")
            cmd.add_argument("--limit",type=int,required=True)
            cmd.add_argument("--games")
            cmd.add_argument("--query")
            cmd.add_argument("--authorize-scrape",action="store_true",required=True)
        elif action=="scrape-one":
            cmd.add_argument("--worker",type=Path,required=True)
            cmd.add_argument("--game",required=True)
            cmd.add_argument("--query",required=True)
            cmd.add_argument("--authorize-scrape",action="store_true",required=True)
        else:
            cmd.add_argument("--worker",type=Path,required=True)
            cmd.add_argument("--database",type=Path,required=True)
            cmd.add_argument("--limit",type=int,required=True)
            cmd.add_argument("--platform")
            cmd.add_argument("--authorize-scrape",action="store_true",required=True)
    a=p.parse_args()
    try:
        if a.action=="import":
            result=import_plan(a.plan,a.sha256,a.probe,a.output)
        else:
            lib=Library.load(a.dist,a.ref,a.public_key,a.stage,a.database if a.action=="scrape-repair" else None)
            lib.public=pinned_public(a.public_key)
            if a.action=="edit":
                raw=read_handoff(a.request.parent,a.request.name,65536)
                require(c.digest(raw)==a.request_sha256,"EDIT_REQUEST_CHANGED")
                req=c.decode(raw)
                require(set(req)=={"game","changes","images"},"EDIT_REQUEST_FIELDS")
                result=edit_candidate(lib,req["game"],a.generation,req["changes"],req["images"],a.output)
            elif a.action=="scrape-repair":
                if a.native_platform:
                    from gaming_manager_native_editorial import repair_native
                    result=repair_native(lib,a.generation,a.output,platform=a.native_platform,
                                         provider=a.provider,limit=a.limit,
                                         gids=a.games.split(",") if a.games else [],query=a.query)
                else:
                    from gaming_manager_repair import repair
                    result=repair(lib,a.generation,a.worker,a.database,a.output,provider=a.provider,limit=a.limit,
                                  gids=a.games.split(",") if a.games else None,query=a.query)
            elif a.action=="scrape-one":
                from gaming_manager_selected import selected_scrape
                result=selected_scrape(lib,a.generation,a.game,a.query,a.worker,a.output)
            elif a.action=="withdraw-plan":
                from gaming_manager_selected import withdrawal_plan
                result=withdrawal_plan(lib,a.generation,a.games.split(","),a.output)
            elif a.action=="scrape":
                result=scrape_new(lib,a.generation,a.worker,a.limit,a.platform,a.output,a.database)
            else:
                binding=discover()
                private_dir(STATE)
                with lock(STATE):
                    require_stable_mount(binding)
                    def scan():
                        require_stable_mount(binding)
                        return direct_scan(DirectRead(binding))
                    result=signed_commit(lib,a.generation,a.key_directory,a.output,scan)
                    require_stable_mount(binding)
        print(json.dumps(result,indent=2))
    except Exception as e:
        from gaming_manager_diagnostics import report
        report(a.action, e)
        raise SystemExit(2) from None
    finally:
        print("PUBLICATION=NO; MASTER_MODIFIED=NO; EMUELEC_MODIFIED=NO")
if __name__=="__main__":
    main()
