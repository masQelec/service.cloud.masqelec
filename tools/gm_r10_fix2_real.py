"""One authorized local seal via the same persistent queue as Gaming Manager."""
import argparse
import json
from pathlib import Path
import time

from gaming_manager_queue import PersistentJobs
from gaming_manager_workspace import read
from gaming_manager_desktop_model import Library, TERMINAL
from gaming_manager_publish import check_origin, remote_head
from gaming_ubuntu_stage import GitBaseline, validate_baseline, native_port
from gaming_ubuntu_download import pinned_public
from gaming_manager_diagnostics import report as blocked
from lib import gaming_navigation as nav


def require(ok, code):
    if not ok:
        raise ValueError(code)


def run(state):
    client=PersistentJobs(state)
    require(all(row["status"] in TERMINAL for row in client.rows.values()),"TASKS_ACTIVE")
    failed=sorted((r for r in client.rows.values() if r["status"]=="FAILED"),
                  key=lambda r:r["created"])
    if failed:
        print("LAST_FAILED_ACTION="+failed[-1]["action"],flush=True)
    pointer=read(state)
    require(pointer is not None and pointer["stage"],"CANDIDATE_REQUIRED")
    dist=Path(pointer["dist"])
    check_origin(dist)
    remote=remote_head(dist)
    require(remote==pointer["ref"],"BASELINE_NOT_REMOTE_HEAD")
    public=pinned_public(pointer["public-key"])
    old,previous,_=validate_baseline(GitBaseline(dist,remote),public)
    lib=Library.load(dist,remote,pointer["public-key"],pointer["stage"])
    require(old["revision"]==17 and lib.manifest["revision"]==18
            and lib.manifest["generation"]==pointer["generation"],"EXPECTED_REVISIONS")
    require(nav.has_native(previous),"NATIVE_CATALOG_REQUIRED")
    print("CANDIDATE_GAMES="+str(len(lib.games))+" BASELINE_REVISION=17 CANDIDATE_REVISION=18",flush=True)
    print("Se creará solo un candidato Git local, sin publicar ni activar.",flush=True)
    if input("Autorizar firma local (FIRMAR): ").strip()!="FIRMAR":
        print("LOCAL_SIGNING=NOT_AUTHORIZED")
        return 2
    from gaming_manager_preferences import load, signing_directory
    keydir=signing_directory(load(state)["key_directory"],pointer["public-key"],(dist,pointer["stage"],Path.home()/"GamingCloud"))
    fields={k:pointer[k] for k in ("dist","ref","public-key","stage","generation")}
    fields.update({"key-directory":str(keydir),"approved":True})
    jid=client.submit("seal",fields)
    print("JOB="+jid,flush=True)
    print("JOB_LOG="+str(state/jid/"output.log"),flush=True)
    last=None
    while True:
        client.tick()
        row=client.rows[jid]
        if row["status"]!=last:
            last=row["status"]
            print("JOB_STATUS="+last,flush=True)
        if last in TERMINAL:
            break
        time.sleep(2)
    require(read(state)==pointer,"ACTIVE_LIBRARY_CHANGED")
    require(remote_head(dist)==remote,"REMOTE_CATALOG_CHANGED")
    print("ACTIVE_LIBRARY_PRESERVED=PASS; PUBLISHED_REVISION=17",flush=True)
    if last!="DONE":
        # Never echo the full output.log (which could contain old external
        # command output). Only display diagnostics produced by this version.
        for line in client.log(jid).splitlines():
            if line.startswith(("BLOCKED=","DIAGNOSTIC=")):
                print(line)
        return 2
    result=json.loads((client.result(jid)/"report.json").read_bytes())
    require(result["signed"] is True and result["published"] is False
            and result["parent"]==remote,"LOCAL_SIGNATURE_REPORT")
    signed=GitBaseline(dist,result["commit"])
    manifest,indexed,resolver=validate_baseline(signed,public)
    require(manifest==lib.manifest and indexed["games"]==lib.games
            and resolver["paths"]==lib.resolver,"SIGNED_CANDIDATE_MISMATCH")
    require(native_port(signed,manifest,public)==native_port(GitBaseline(dist,remote),old,public),
            "NATIVE_MANIFEST_CHANGED")
    print("SIGNED_COMMIT="+result["commit"])
    print("NATIVE_PRESERVED=PASS; LOCAL_SIGNATURE=PASS; CATALOG_PUBLICATION=NO")
    return 0


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state",required=True,type=Path)
    a=p.parse_args()
    try:
        raise SystemExit(run(a.state))
    except Exception as exc:
        blocked("seal",exc)
        raise SystemExit(2) from None
