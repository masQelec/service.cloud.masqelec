"""G3 Ubuntu producer: seal the exact active library plus native sidecar, locally only."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

from lib import gaming_native_catalog as nc, native_port_manifest as native
from lib import gaming_navigation as nav, gaming_catalog as c
from lib.gaming_catalog_runtime import read_handoff
from gaming_ubuntu_stage import GitBaseline, validate_baseline, write_file
from gaming_manager_publish import git, changed, check_origin, remote_head, BRANCH
from gaming_manager_desktop_model import Library
from gaming_manager_operations import signed_commit
from gaming_manager import direct_scan, identities, require_stable_mount, safe_output
from gaming_import_transfer import lock, private_dir, record
from gaming_remote_qualification import discover, DirectRead, STATE, MOUNT
import gaming_manager_workspace as workspace

def key_check(key, public, forbidden):
    key = Path(key).absolute()
    native.require(key == key.resolve(strict=True) and key.name == "navigation-signing.pem",
                   "NATIVE_KEY_LOCATION")
    native.require(not any(key.is_relative_to(Path(p).resolve()) for p in forbidden),
                   "NATIVE_KEY_LOCATION")
    from lib.gaming_storage import read_private
    read_private(key)
    native.public_check(public)
    # Verify the existing key pair before copying any editorial objects.
    native.require(native.openssl("pkey","-in",key,"-pubout","-passin","pass:")==public,
                   "NATIVE_KEY_MISMATCH")
    return key

def prepare(lib, inventory, key, output, scanner, parent, guard=lambda: None, final_guard=lambda: None):
    """Parent is authenticated lab head. No checkout, no push, no active-pointer change."""
    public = lib.public
    port = native.inventory(inventory)
    base = lib.baseline
    native.require(base.ref == parent, "NATIVE_BASE_NOT_REMOTE_HEAD")
    old, oldindex, oldresolver = validate_baseline(base,public)
    if nav.has_native(oldindex):
        from gaming_ubuntu_stage import native_port
        native.require(native_port(base,old,public)==port,"NATIVE_MANIFEST_CHANGED")
    wanted = {gid:(path,lib.games[gid]["resource_revision"]) for gid,path in lib.resolver.items()}
    native.require(oldindex["games"].keys() <= lib.games.keys()
                   and all(lib.resolver[g]==p for g,p in oldresolver["paths"].items()),
                   "NATIVE_IDENTITY_CHANGED")
    guard()
    key = key_check(key,public,(base.repo,output,MOUNT,Path.home()/"GitHub"))
    native.require(identities(scanner())==wanted,"LIVE_RESOURCES_CHANGED")
    output = safe_output(output,(base.repo,MOUNT,key.parent))
    private_dir(output)
    manifest=lib.manifest
    standalone=native.sign(port,key,public)
    raw=nc.sign(manifest,port,key,public)
    signed_ref=parent
    if manifest!=old:
        native.require(lib.stage is not None,"EDITORIAL_STAGE_REQUIRED")
        signed_ref=signed_commit(lib,manifest["generation"],key.parent,output/"editorial",scanner)["commit"]
    signed=GitBaseline(base.repo,signed_ref)
    native.require(validate_baseline(signed,public)==(manifest,
                   {"schema":nav.VERSION,"library":nav.LIBRARY,"games":lib.games},
                   nav.resolver_object(manifest,lib.resolver)),"NATIVE_EDITORIAL_READBACK")
    path=nc.object_path(manifest)
    prior=signed.read(path,nc.LIMIT)
    native.require(prior is None or prior==raw,"NATIVE_CATALOG_CONFLICT")
    guard()
    with tempfile.TemporaryDirectory() as tmp:
        env={"GIT_INDEX_FILE":str(Path(tmp)/"index")}
        git(base.repo,"read-tree",signed_ref,extra_env=env)
        if prior is None:
            oid=git(base.repo,"hash-object","-w","--stdin",input=raw,extra_env=env).strip()
            git(base.repo,"update-index","-z","--index-info",
                input=b"100644 "+oid+b"\t"+path.encode()+b"\0",extra_env=env)
        tree=git(base.repo,"write-tree",extra_env=env).decode().strip()
        candidate=parent if not changed(base.repo,parent,signed_ref) and prior is not None else git(
            base.repo,"commit-tree",tree,"-p",parent,"-m","R26: signed editorial and native catalog candidate",extra_env=env).decode().strip()
    delta=changed(base.repo,parent,candidate)
    expected=changed(base.repo,parent,signed_ref)
    if prior is None: expected[path]="A"
    native.require(delta==expected and all(v=="A" or (p==nav.MANIFEST and v=="M") for p,v in delta.items()),
                   "NATIVE_DIFF")
    receiver=GitBaseline(base.repo,candidate)
    native.require(validate_baseline(receiver,public)==validate_baseline(signed,public),"NATIVE_NAVIGATION_CHANGED")
    native.require(receiver.read(path,nc.LIMIT)==raw,"NATIVE_COMMIT_READBACK")
    nc.authenticate(raw,manifest,public)
    native.authenticate(standalone,public)
    native.require(identities(scanner())==wanted,"LIVE_RESOURCES_CHANGED")
    guard()
    write_file(output,"native-catalog.json",raw)
    write_file(output,"smg.signed.json",standalone)
    git(base.repo,"update-ref","refs/masqelec/gaming-candidates/"+candidate,candidate)
    report={"schema":"gaming-native-release/1","branch":BRANCH,"parent":parent,"commit":candidate,
            "navigation":manifest,"games_preserved":len(lib.games),"object":path,
            "catalog_sha256":native.sha(raw),"manifest_sha256":native.sha(standalone),
            "port_revision":port["revision"],"files":2376,"data_bytes":port["data_bytes"],
            "signed":True,"published":False,"launch":False,"download":False}
    final_guard()
    record(output,report,"report.json")
    return report

def verify_result(output, lib, public):
    """Read back a durable job; never treat an old generation as current."""
    report=c.decode(read_handoff(output,"report.json",65536))
    native.require(report["schema"]=="gaming-native-release/1" and report["published"] is False
                   and report["signed"] is True and report["navigation"]==lib.manifest
                   and report["parent"]==lib.baseline.ref and report["branch"]==BRANCH
                   and report["games_preserved"]==len(lib.games),"NATIVE_RESULT_STALE")
    raw=read_handoff(output,"native-catalog.json",nc.LIMIT)
    standalone=read_handoff(output,"smg.signed.json",native.LIMIT)
    native.require(native.sha(raw)==report["catalog_sha256"] and native.sha(standalone)==report["manifest_sha256"],
                   "NATIVE_RESULT_HASH")
    port=nc.authenticate(raw,lib.manifest,public)["port"]
    native.require(native.authenticate(standalone,public)==port,"NATIVE_RESULT_PORT")
    repo=lib.baseline.repo
    ref=report["commit"]
    if ref!=report["parent"]:
        native.require(git(repo,"rev-list","--parents","-n","1",ref).decode().split()==[ref,report["parent"]],
                       "NATIVE_RESULT_PARENT")
    receiver=GitBaseline(repo,ref)
    native.require(report["object"]==nc.object_path(lib.manifest) and receiver.read(report["object"],nc.LIMIT)==raw
                   and validate_baseline(receiver,public)==(lib.manifest,
                      {"schema":nav.VERSION,"library":nav.LIBRARY,"games":lib.games},
                      nav.resolver_object(lib.manifest,lib.resolver)), "NATIVE_RESULT_COMMIT")
    return report

def latest(state, lib, public, rows):
    for row in sorted(rows.values(),key=lambda r:r["created"],reverse=True):
        if row["action"]!="native-release" or row["status"]!="DONE":
            continue
        try:
            return verify_result(Path(state)/row["id"]/"result",lib,public)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
            continue
    return None

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("dist","public-key","inventory","signing-key","output","state"):
        p.add_argument("--"+name,type=Path,required=True)
    for name in ("ref","generation"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--stage",type=Path)
    p.add_argument("--authorize-sign",action="store_true",required=True)
    a=p.parse_args()
    try:
        active=workspace.read(a.state)
        native.require(active is not None and all(active[k]==str(v) for k,v in
            (("dist",a.dist),("ref",a.ref),("generation",a.generation),("public-key",a.public_key),
             ("stage",a.stage or ""))),"WORKSPACE_CHANGED")
        lib=Library.load(a.dist,a.ref,a.public_key,a.stage)
        lib.public=a.public_key.read_bytes()
        native.require(lib.manifest["generation"]==a.generation,"WORKSPACE_CHANGED")
        key_check(a.signing_key,lib.public,(a.dist,a.state,MOUNT,Path.home()/"GitHub"))
        check_origin(a.dist)
        native.require(remote_head(a.dist)==a.ref,"NATIVE_BASE_NOT_REMOTE_HEAD")
        binding=discover()
        private_dir(STATE)
        with lock(STATE):
            def guard():
                require_stable_mount(binding)
                native.require(workspace.read(a.state)==active,"WORKSPACE_CHANGED")
            def scan():
                guard()
                return direct_scan(DirectRead(binding))
            def final_guard():
                guard()
                native.require(remote_head(a.dist)==a.ref,"REMOTE_HEAD_CHANGED")
            report=prepare(lib,a.inventory.read_bytes(),a.signing_key,a.output,scan,a.ref,guard,final_guard)
        print("CANDIDATE_COMMIT="+report["commit"])
        print("NATIVE_SIGNATURE=PASS")
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as e:
        print("BLOCKED="+(str(e) if re.fullmatch("[A-Z0-9_]+",str(e)) else type(e).__name__))
        raise SystemExit(2) from None
    finally:
        print("PUBLICATION=NO; MASTER_MODIFIED=NO; EMUELEC_MODIFIED=NO")
if __name__=="__main__":
    main()
