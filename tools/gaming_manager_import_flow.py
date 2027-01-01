"""Resumable unsigned import/catalogue/editorial flow; no appliance or publication."""
import argparse
import os
from pathlib import Path
import uuid

from lib import gaming_catalog as c, gaming_navigation as nav
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import private_dir, record, fingerprint, lock
from gaming_manager_operations import import_plan, require, pinned_public_for, exact_plan
from gaming_ubuntu_download import pinned_public
from gaming_manager import require_stable_mount, direct_scan, build_candidate
from gaming_remote_qualification import discover, DirectRead, STATE, preflight
from gaming_manager_desktop_model import Library
from gaming_manager_selected import selected_scrape
import gaming_manager_workspace as ws

ACTION = "import-flow"


def request_check(doc):
    require(isinstance(doc,dict) and set(doc)=={"mode","workspace","worker","plan","sha256","limit","approved"}
            and doc["mode"] in {"import","new"} and doc["approved"] is True
            and isinstance(doc["workspace"],dict) and set(doc["workspace"])==ws.FIELDS
            and all(isinstance(v,str) for v in doc["workspace"].values())
            and isinstance(doc["worker"],str) and Path(doc["worker"]).is_absolute()
            and type(doc["limit"]) is int and 1<=doc["limit"]<=100
            and isinstance(doc["plan"],str) and isinstance(doc["sha256"],str),"FLOW_REQUEST_INVALID")
    require((doc["mode"]=="new" and not doc["plan"] and not doc["sha256"]) or
            (doc["mode"]=="import" and Path(doc["plan"]).is_absolute() and c.SHA.fullmatch(doc["sha256"])),
            "FLOW_PLAN_INVALID")
    return doc


def load_library(pointer):
    lib=Library.load(pointer["dist"],pointer["ref"],pointer["public-key"],pointer["stage"] or None,pointer["database"] or None)
    lib.public=pinned_public(pointer["public-key"])
    require(lib.manifest["generation"]==pointer["generation"],"WORKSPACE_CHANGED")
    return lib


def plan_rows(req, *, validate_source=True):
    if req["mode"]=="new": return []
    p=Path(req["plan"])
    doc=c.decode(read_handoff(p.parent,p.name,64*1024**2))
    require(fingerprint(doc)==req["sha256"],"PLAN_SHA_CHANGED")
    if validate_source: exact_plan(p,req["sha256"])
    rows=doc["files"]
    require(rows and all(x["destination"].startswith("roms/") and x["state"] in {"NEW","IDENTICAL"} for x in rows),
            "FLOW_ROM_PLAN_REQUIRED")
    return rows


def import_verified(folder, req, rows):
    receipt=c.decode(read_handoff(folder,"receipt.json",64*1024**2))
    require(receipt["plan_sha256"]==req["sha256"] and receipt["publication_authorized"] is False
            and set(receipt["files"])=={r["destination"] for r in rows},"FLOW_IMPORT_RECEIPT_INVALID")
    for row in rows:
        got=receipt["files"][row["destination"]]
        require(got["status"]=="VERIFIED" and got["sha256"]==row["sha256"] and got["bytes"]==row["size"],
                "FLOW_IMPORT_RECEIPT_INVALID")


def catalogue(pointer, output):
    lib=load_library(pointer)
    binding=discover()
    private_dir(STATE)
    with lock(STATE):
        require_stable_mount(binding)
        require(preflight(binding)["inventory_match"],"FLOW_INVENTORY_MISMATCH")
        def scan():
            require_stable_mount(binding)
            return direct_scan(DirectRead(binding))
        report=build_candidate(lib.baseline,pinned_public_for(lib),scan,output,previous_stage=lib.stage)
        require_stable_mount(binding)
    return report


def checked_candidate(pointer, path, *, targets=None, gid=None):
    old=load_library(pointer)
    new=ws.verified(pointer["dist"],pointer["ref"],pointer["public-key"],path,pointer["database"])
    lib=load_library(new)
    require(old.games.keys()<=lib.games.keys(),"FLOW_LOST_GAME")
    require(all(old.games[g]==lib.games[g] and old.resolver.get(g)==lib.resolver.get(g)
                for g in old.games if g!=gid),"FLOW_UNRELATED_GAME_CHANGED")
    if gid is not None:
        require(old.games.keys()==lib.games.keys() and old.resolver==lib.resolver and
                old.games[gid]["resource_revision"]==lib.games[gid]["resource_revision"],"FLOW_RESOURCE_CHANGED")
    elif targets is not None:
        require(set(lib.resolver.values())-set(old.resolver.values())<=targets and
                set(lib.games)-set(old.games)<={g for g,p in lib.resolver.items() if p in targets},
                "FLOW_UNRELATED_GAME_ADDED")
        require(targets<=set(lib.resolver.values()),"FLOW_IMPORTED_GAME_MISSING")
    return new


def eligible(pointer, targets, limit):
    from gaming_ubuntu_stage import validate_baseline
    lib=load_library(pointer)
    _, historical, _=validate_baseline(lib.baseline,pinned_public_for(lib))
    return sorted(g for g,p in lib.resolver.items()
                  if p.startswith("roms/") and (targets is None or p in targets)
                  and g not in historical["games"] and not lib.games[g]["images"]
                  and not any(k in lib.games[g] for k in nav.EDITORIAL))[:limit]


def binding_pin():
    # Keep one account/executable/mount identity across phases and resumptions.
    # Only the SHA is persisted, not account configuration or credentials.
    from dataclasses import asdict
    binding=discover()
    require_stable_mount(binding)
    return c.digest(c.encode({k:str(v) for k,v in asdict(binding).items()}))


def run(state, req, output):
    req=request_check(req); state=Path(state); output=Path(output)
    rows=plan_rows(req,validate_source=not (output/"flow.json").exists())
    targets={r["destination"] for r in rows if r["state"]=="NEW"} if req["mode"]=="import" else None
    private_dir(output)
    journal=output/"flow.json"
    if journal.exists() or journal.is_symlink():
        j=c.decode(read_handoff(output,journal.name,256*1024))
        require(j["request_sha256"]==c.digest(c.encode(req)),"FLOW_REQUEST_CHANGED")
    else:
        require(ws.read(state)==req["workspace"],"WORKSPACE_CHANGED")
        j={"request_sha256":c.digest(c.encode(req)),"pointer":req["workspace"],
           "phase":"import" if req["mode"]=="import" else "select","attempt":"",
           "pending":None,"remaining":[],"completed":[],"skipped":[],"binding":binding_pin()}
    def fence():
        require(binding_pin()==j["binding"],"FLOW_MOUNT_BINDING_CHANGED")
    def save(): record(output,j,journal.name)
    def advance(phase):
        j.update(phase=phase,attempt="");save()
    def attempt():
        if j["attempt"]:
            name=j["attempt"]
            require(name.startswith("attempt-") and name[8:].isalnum() and len(name)==40,"FLOW_ATTEMPT_INVALID")
            p=output/name
            if (p/("receipt.json" if j["phase"]=="import" else "report.json")).is_file(): return p
        j["attempt"]="attempt-"+uuid.uuid4().hex;save()
        return output/j["attempt"]
    def commit_pointer(new, next_phase, completed=None):
        j["pending"]={"pointer":new,"phase":next_phase,"completed":completed}
        save()
        finish_pending()
    def finish_pending():
        p=j["pending"]
        if not p: return
        fence()
        old=j["pointer"]; new=p["pointer"]
        verified=ws.verified(new["dist"],new["ref"],new["public-key"],new["stage"],new["database"])
        require(verified==new,"FLOW_ACTIVATION_INVALID")
        active=ws.read(state)
        if active!=new:
            require(active==old,"WORKSPACE_CHANGED")
            ws.activate(state,old,new["dist"],new["ref"],new["public-key"],new["stage"],new["database"],required_doc=new)
        j["pointer"]=new
        if p["completed"]:
            require(j["remaining"][0]==p["completed"],"FLOW_ORDER_CHANGED")
            j["completed"].append(j["remaining"].pop(0))
        j.update(pending=None,phase=p["phase"],attempt="")
        save()
    finish_pending()
    require(ws.read(state)==j["pointer"],"WORKSPACE_CHANGED")
    save()
    while j["phase"]!="done":
        require(ws.read(state)==j["pointer"],"WORKSPACE_CHANGED")
        fence()
        print("FLOW_PHASE="+j["phase"].upper(),flush=True)
        if j["phase"]=="import":
            p=attempt()
            if not (p/"receipt.json").is_file(): import_plan(req["plan"],req["sha256"],None,p)
            import_verified(p,req,rows)
            fence()
            advance("catalog")
        elif j["phase"]=="catalog":
            p=attempt()
            if not (p/"report.json").is_file(): catalogue(j["pointer"],p)
            fence()
            new=checked_candidate(j["pointer"],p,targets=targets)
            commit_pointer(new,"select")
        elif j["phase"]=="select":
            require(j["pointer"]["stage"],"CANDIDATE_REQUIRED")
            j["remaining"]=eligible(j["pointer"],targets,req["limit"])
            advance("scrape")
        elif j["phase"]=="scrape":
            if not j["remaining"]:
                advance("done");continue
            gid=j["remaining"][0]
            p=attempt()
            lib=load_library(j["pointer"])
            try:
                if not (p/"report.json").is_file():
                    selected_scrape(lib,lib.manifest["generation"],gid,None,Path(req["worker"]),p,automatic=True)
            except ValueError as exc:
                # Unsupported/no match is actionable, not a successful editorial import.
                if str(exc) not in {"SCRAPER_PLATFORM_NOT_QUALIFIED","SCRAPER_NO_MATCH","SCRAPER_NO_MATCH_OR_CACHE"}: raise
                print("FLOW_EDITORIAL_REVIEW="+str(exc),flush=True)
                j["skipped"].append({"game":gid,"reason":str(exc)})
                j["remaining"].pop(0);j["attempt"]="";save()
                continue
            fence()
            report=c.decode(read_handoff(p,"report.json",65536))
            require(report["game"]==gid and report["previous_generation"]==j["pointer"]["generation"] and
                    report["published"] is False,"FLOW_SCRAPE_REPORT_INVALID")
            new=checked_candidate(j["pointer"],p/"candidate",gid=gid)
            require(new["generation"]==report["candidate"]["generation"],"FLOW_CANDIDATE_MISMATCH")
            commit_pointer(new,"scrape",gid)
        else:
            raise ValueError("FLOW_PHASE_INVALID")
    require(ws.read(state)==j["pointer"],"WORKSPACE_CHANGED")
    report={"workspace":j["pointer"],"completed":j["completed"],"review":j["skipped"],
            "signed":False,"published":False}
    record(output,report,"report.json")
    print("FLOW_COMPLETE="+str(len(j["completed"])),flush=True)
    if j["skipped"]: print("FLOW_REVIEW="+str(len(j["skipped"])),flush=True)
    return report


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("--state",required=True,type=Path);p.add_argument("--request",required=True,type=Path)
    p.add_argument("--request-sha256",required=True);p.add_argument("--output",required=True,type=Path)
    a=p.parse_args()
    try:
        require(a.request.parent==a.output.parent and a.request.name=="flow-request.json" and
                a.output.name=="result" and a.output.parent.parent==a.state,"FLOW_PATH_INVALID")
        raw=read_handoff(a.request.parent,a.request.name,65536)
        require(c.digest(raw)==a.request_sha256,"FLOW_REQUEST_CHANGED")
        print(c.encode(run(a.state,c.decode(raw),a.output)).decode(),flush=True)
    except Exception as exc:
        from gaming_manager_diagnostics import report
        report(ACTION,exc)
        raise SystemExit(2) from None
    finally:
        print("PUBLICATION=NO; MASTER_MODIFIED=NO; EMUELEC_MODIFIED=NO")


if __name__=="__main__":main()
