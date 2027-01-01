"""Prepare a local signed native catalog commit. Never push or activate."""
import argparse
import os
from pathlib import Path
import tempfile
from lib import gaming_native_catalog as nc, native_port_manifest as native
from gaming_ubuntu_stage import GitBaseline, validate_baseline
from gaming_manager_publish import git, changed
from gaming_import_transfer import record

def prepare(repo, parent, inventory, public, private, output):
    base = GitBaseline(repo, parent)
    manifest, index, resolver = validate_baseline(base, public)
    raw = nc.sign(manifest, native.inventory(inventory), private, public)
    path = nc.object_path(manifest)
    prior = base.read(path, nc.LIMIT)
    native.require(prior is None or prior == raw, "NATIVE_CATALOG_CONFLICT")
    output = Path(output)
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    if prior is None:
        with tempfile.TemporaryDirectory() as tmp:
            env={"GIT_INDEX_FILE":str(Path(tmp)/"index")}
            git(repo,"read-tree",parent,extra_env=env)
            oid=git(repo,"hash-object","-w","--stdin",input=raw,extra_env=env).strip()
            git(repo,"update-index","-z","--index-info",
                input=b"100644 "+oid+b"\t"+path.encode()+b"\0",extra_env=env)
            tree=git(repo,"write-tree",extra_env=env).decode().strip()
            candidate=git(repo,"commit-tree",tree,"-p",parent,"-m","R26: native SMG catalog candidate",extra_env=env).decode().strip()
        native.require(changed(repo,parent,candidate)=={path:"A"}, "NATIVE_DIFF")
        new=GitBaseline(repo,candidate)
        native.require(validate_baseline(new,public)==(manifest,index,resolver), "NATIVE_NAVIGATION_CHANGED")
        native.require(new.read(path,nc.LIMIT)==raw,"NATIVE_COMMIT_READBACK")
        git(repo,"update-ref","refs/masqelec/gaming-candidates/"+candidate,candidate)
    else:
        candidate=parent
    (output/"native-catalog.json").write_bytes(raw)
    report={"parent":parent,"commit":candidate,"generation":manifest["generation"],
            "revision":manifest["revision"],"games_preserved":len(index["games"]),
            "object":path,"sha256":native.sha(raw),"published":False,"signed":True,
            "launch":False,"download":False}
    record(output,report,"report.json")
    return report

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("dist","inventory","public-key","signing-key","output"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--ref",required=True)
    p.add_argument("--authorize-sign",action="store_true",required=True)
    a=p.parse_args()
    try:
        secret=a.signing_key.resolve(strict=True)
        for root in (a.output,a.dist,Path.home()/"GamingCloud",Path.home()/"GitHub"):
            native.require(not secret.is_relative_to(root.resolve()),"NATIVE_KEY_LOCATION")
        output = a.output.resolve()
        for root in (a.dist,Path.home()/"GamingCloud"):
            native.require(not output.is_relative_to(root.resolve()),"NATIVE_OUTPUT_LOCATION")
        raw=a.inventory.read_bytes()
        report=prepare(a.dist,a.ref,raw,a.public_key.read_bytes(),secret,output)
        print("CANDIDATE_COMMIT="+report["commit"])
    except Exception as exc:
        from gaming_manager_diagnostics import report as blocked
        blocked("native-seal", exc)
        raise SystemExit(2) from None
    finally:
        print("PUBLICATION=NO; MASTER_MODIFIED=NO; EMUELEC_MODIFIED=NO")
if __name__=="__main__":
    main()
