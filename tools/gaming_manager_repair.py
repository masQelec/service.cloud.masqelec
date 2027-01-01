"""GM-R02: bounded multiprovider repair of missing editorial fields.

Only an unsigned candidate is produced. No writes to ROMs, SQLite, or the
active workspace; the normal GUI review/CAS explicitly adopts the candidate.
"""
import argparse
from collections import Counter
from contextlib import ExitStack, closing
import sqlite3
import time
import gaming_manager_launchbox as lb
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import unicodedata

from lib import gaming_catalog as c, gaming_navigation as nav
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import lock, private_dir, lease_fds
from gaming_remote_qualification import discover, STATE, DirectRead
from gaming_manager import editorial_mapping, safe_output, require_stable_mount, direct_scan, identities, build_editorial_candidate
from gaming_ubuntu_stage import write_file
from gaming_manager_operations import WORKER_FILES, require, pinned_public_for
from gaming_manager_editorial_db import worker_base, exclusive_file

PROVIDERS = ("launchbox", "screenscraper", "thegamesdb", "mobygames", "igdb", "openretro")
ADAPTER = "prepare-skyscraper-provider-editorial.py"
ADAPTER_SHA = "47d9fd2c5a45ecce7c8003e416510320e97b7bf24527d222f0823c67f3a30b86"
EXCLUDED = frozenset({"ports","gc","wii","3ds","ps2","n64dd","naomi2"})


def policy_path():
    return Path.home()/".config/masqelec/gaming-producer/scraper-providers.json"


def policy(path):
    path = Path(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
            and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1, "PROVIDER_POLICY_PRIVATE_REQUIRED")
    doc = c.decode(read_handoff(path.parent,path.name,16384))
    require(isinstance(doc,dict) and set(doc)=={"schema","providers"} and type(doc["schema"]) is int
            and doc["schema"]==1 and isinstance(doc["providers"],dict)
            and set(doc["providers"])<=set(PROVIDERS), "PROVIDER_POLICY_INVALID")
    budgets = {}
    for name,row in doc["providers"].items():
        require(isinstance(row,dict) and set(row)=={"max_queries","redistribution_authorized"}
                and type(row["max_queries"]) is int and 1<=row["max_queries"]<=100
                and row["redistribution_authorized"] is True, "PROVIDER_POLICY_INVALID")
        budgets[name]=row["max_queries"]
    return budgets


def credential_ready(config,name):
    if name=="launchbox":
        return lb.ready()
    # Never use another provider's credentials. Read only the provider section.
    info=Path(config).lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid() and stat.S_IMODE(info.st_mode)==0o600,
            "PROVIDER_CONFIG_PRIVATE_REQUIRED")
    if name=="openretro":
        return True
    sections={}
    current=""
    for line in config.read_text(encoding="utf-8-sig").splitlines():
        line=line.strip()
        if not line or line.startswith(("#",";")): continue
        if line.startswith("[") and line.endswith("]"):
            current=line[1:-1].lower()
        elif "=" in line:
            key,value=line.split("=",1)
            sections.setdefault(current,{})[key.strip().lower()]=value.strip().strip('"')
    # A global credential may be ScreenScraper's. Require a dedicated section
    # for every additional authenticated provider.
    value=sections.get(name,{}).get("usercreds","")
    if name=="screenscraper" and not value:
        value=sections.get("main",{}).get("usercreds","")
    if name in {"screenscraper","igdb"}:
        a,sep,b=value.partition(":")
        return bool(sep and a and b)
    return bool(value and ":" not in value)


def missing(row):
    fields = sorted(nav.MEDIA-set(row["images"]))
    if not row.get("description","").strip():
        fields.append("description")
    return fields


def plan(lib):
    rows=[]
    for gid in sorted(lib.resolver,key=lambda g:(lib.games[g]["platform"],lib.games[g]["title"].casefold(),g)):
        row=lib.games[gid]
        absent=lib.missing_editorial(gid) if hasattr(lib,"missing_editorial") else missing(row)
        if absent:
            rows.append({"game":gid,"title":row["title"],"platform":row["platform"],
                         "missing":absent,"qualified":row["platform"] not in EXCLUDED
                         and lib.resolver[gid].startswith("roms/"+row["platform"]+"/")})
    return rows


def normalized_title(value):
    return " ".join(unicodedata.normalize("NFKC",value).casefold().split())


def additions(row, entry, current=None):
    """Only add absent fields; never change titles or existing data."""
    meta,images=entry["metadata"],entry["images"]
    title=meta.get("title","")
    if not isinstance(title,str) or not title.strip() or normalized_title(title)!=normalized_title(row["title"]):
        return None
    current=current or {"metadata":{},"images":{}}
    patch={k:v for k,v in meta.items() if k in nav.EDITORIAL|{"description"}
           and k not in current["metadata"] and (k not in row or row[k]=="") and v not in (None,"")}
    media={k:v for k,v in images.items() if k in nav.MEDIA and k not in row["images"] and k not in current["images"]}
    return {"metadata":patch,"images":media}


def quota_stop(log, provider):
    # Bounded private log inspection; never include contents in the report.
    with log.open("rb") as stream:
        stream.seek(max(0,log.stat().st_size-131072))
        text=stream.read(131072).decode(errors="replace")
    if re.search(r"HTTP status\s+429\b|(?:reached|exceeded)[^\n]{0,80}request limit|request limit[^\n]{0,30}(?:reached|exceeded)|quota (?:exceeded|exhausted)|too many requests",text,re.I):
        return True
    if provider=="screenscraper":
        counters=re.findall(r"requests remaining:\s*(\d+)",text,re.I)
        return not counters or min(map(int,counters))<200
    return False


def repair(lib, expected, worker, database, output, *, provider="auto", limit=10, gids=None, query=None):
    require(lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    require(provider=="auto" or provider in PROVIDERS,"PROVIDER_UNKNOWN")
    require(type(limit) is int and 1<=limit<=100,"SCRAPE_LIMIT")
    candidates=plan(lib)
    qualified={r["game"]:r for r in candidates if r["qualified"]}
    if gids:
        require(len(gids)<=limit and len(set(gids))==len(gids) and set(gids)<=qualified.keys(),"REPAIR_SELECTION_INVALID")
        selected=list(gids)
    else:
        selected=list(qualified)[:limit]
    require(bool(selected),"NO_MISSING_EDITORIAL_GAMES")
    if query is not None:
        require(len(selected)==1 and provider!="auto","REPAIR_QUERY_REQUIRES_SINGLE_PROVIDER")
        from gaming_manager_selected import query_value
        query=query_value(query)
        require(not any(ch in query for ch in (chr(34),chr(92),";")),"SCRAPE_QUERY_INVALID")
        require("=" not in query or provider in {"screenscraper","launchbox"},"SCRAPE_QUERY_PROVIDER_ID_UNSUPPORTED")
    base=worker_base(database)
    worker=Path(worker).resolve(strict=True)
    require(worker.name=="gamingcloud-worker.py","WORKER_PATH")
    config=base/"gamingcloud.ini"
    budgets=policy(policy_path())
    order=[p for p in PROVIDERS if p in budgets and (provider=="auto" or provider==p)]
    require(order,"PROVIDER_NOT_AUTHORIZED")
    binding=discover()
    # Ubuntu remains RW. No mount transition is performed.
    require_stable_mount(binding)
    safe_output(output,(binding.mount,base,*([lib.stage] if lib.stage else []),lib.baseline.repo,worker.parent))
    private_dir(output)
    ready={p:credential_ready(config,p) for p in order}
    require(any(ready.values()),"PROVIDER_CREDENTIALS_MISSING")
    w=None
    if any(ready[p] for p in order if p!="launchbox"):
        tools=private_dir(output/"worker-tools")
        for name,digest in {**WORKER_FILES,ADAPTER:ADAPTER_SHA}.items():
            raw=read_handoff(worker.parent,name,1024**2)
            require(c.digest(raw)==digest,"WORKER_SOURCE_PIN")
            write_file(tools,name,raw)
        w=runpy.run_path(str(tools/worker.name))
        require(set(w["EXCLUDED"])==EXCLUDED,"PROVIDER_PLATFORM_POLICY_CHANGED")
        binary=Path("/usr/local/bin/Skyscraper")
        require(w["file_sha"](binary)==w["BINARY_SHA"],"SCRAPER_BINARY_PIN")
        w["inspect_config"](config)
        adapter=w["module"](tools/ADAPTER,"gm_r02_adapter")
        exporter=Path.home()/"GitHub/EmuELEC-Addon/tools/prepare-retrobat-editorial.py"
        require(exporter.is_file(),"C13_EXPORTER_MISSING")
        helptext=subprocess.run([str(binary),"--help"],capture_output=True,check=True,timeout=30).stdout.decode(errors="replace")
        require("--query" in helptext,"SCRAPER_QUERY_UNSUPPORTED")
    mapping=editorial_mapping(lib)
    wanted={g:(p,lib.games[g]["resource_revision"]) for g,p in lib.resolver.items()}
    require(mapping["games"]=={p:{"gc_id":g,"resource_revision":rev} for g,(p,rev) in wanted.items()},"MAPPING_CHANGED")
    root=binding.mount/"roms"
    stopped=set()
    used=Counter()
    patches={}
    origins={}
    objects={}
    attempts=[]
    private_dir(STATE)
    with lock(STATE), exclusive_file(base/"state/worker.lock") as worker_fd, ExitStack() as stack:
        index=stack.enter_context(closing(lb.open_index())) if ready.get("launchbox") else None
        fds=(*lease_fds(),worker_fd)
        def scanner():
            require_stable_mount(binding)
            live=direct_scan(DirectRead(binding))
            require(identities(live)==wanted,"RESOURCE_CHANGED")
            return live
        scanner()
        for gid in selected:
            row=lib.games[gid]
            path,rev=wanted[gid]
            before=w["revision"](root,path) if w else None
            if w: require(before[0]==rev,"RESOURCE_CHANGED")
            patch={"metadata":{},"images":{}}
            origins[gid]={}
            for p in order:
                if not ready[p] or p in stopped or used[p]>=budgets[p] or (p=="openretro" and row["platform"]!="amiga"):
                    continue
                remaining=set(qualified[gid]["missing"])-patch["metadata"].keys()-patch["images"].keys()
                if not remaining:
                    break
                require_stable_mount(binding)
                if p=="launchbox":
                    if used[p]: time.sleep(1)
                    used[p]+=1
                    print(f"REPAIR={gid} PROVIDER={p} CALL={used[p]}",flush=True)
                    try:
                        add,raw_objects,evidence=lb.retrieve(index,row,path,remaining,query=query,game_id=gid)
                    except (ValueError,OSError,sqlite3.Error):
                        stopped.add(p)
                        attempts.append({"game":gid,"provider":p,"status":"PROVIDER_ERROR_STOPPED"})
                        continue
                    require_stable_mount(binding)
                    for field in list(add["metadata"])+list(add["images"]):
                        origins[gid][field]=p
                    for image in add["images"].values():
                        key=c.media_path(image)
                        raw=c.check_media(raw_objects[key],image)
                        if key not in objects:
                            write_file(output/"objects",key,raw)
                            objects[key]=image
                        else:
                            require(objects[key]==image,"MEDIA_DESCRIPTOR_CONFLICT")
                    patch["metadata"].update(add["metadata"])
                    patch["images"].update(add["images"])
                    attempts.append({"game":gid,"provider":p,**evidence,
                                     "fields":sorted(list(add["metadata"])+list(add["images"]))})
                    continue
                require(w["revision"](root,path)==before,"RESOURCE_CHANGED")
                work=private_dir(private_dir(output/gid)/p)
                cache,gamelists,media=(private_dir(work/d) for d in ("cache","gamelists","media"))
                log=work/"scrape.log"
                used[p]+=1
                print(f"REPAIR={gid} PROVIDER={p} CALL={used[p]}",flush=True)
                # --query title is always scoped to exactly one verified ROM.
                # Default uses ROM identity/name lookup, not title guessing.
                cmd=[binary,"-c",config,"-p",row["platform"],"-s",p,"-i",root/row["platform"],
                     "-d",cache,"-g",gamelists,"-o",media,"-t","1"]
                if query is not None: cmd.append("--query="+query)
                cmd.append(binding.mount/path)
                try:
                    w["run"](cmd,log,fds,1800)
                except (ValueError,subprocess.SubprocessError,OSError):
                    stopped.add(p)
                    attempts.append({"game":gid,"provider":p,"status":"PROVIDER_ERROR_STOPPED"})
                    continue
                require_stable_mount(binding)
                require(w["revision"](root,path)==before,"RESOURCE_CHANGED")
                if quota_stop(log,p):
                    stopped.add(p)
                caches=[d for d in (cache,cache/row["platform"]) if (d/"db.xml").is_file() and (d/"quickid.xml").is_file()]
                if not caches:
                    attempts.append({"game":gid,"provider":p,"status":"NO_CACHE"})
                    continue
                require(len(caches)==1,"SCRAPER_CACHE_AMBIGUOUS")
                editorial=work/"editorial"
                try:
                    adapter.prepare(caches[0],root,row["platform"],editorial,provider=p,gameplay_verified=True)
                except ValueError as exc:
                    if str(exc)!="No valid editorial records": raise
                    attempts.append({"game":gid,"provider":p,"status":"NO_MATCH"})
                    continue
                idx=c.decode(read_handoff(editorial,"index.json",8*1024**2))
                require(idx.get("schema")=="retrobat-editorial/1" and set(idx["games"])=={path},"SCRAPER_WRONG_GAME")
                subset={**mapping,"games":{path:mapping["games"][path]}}
                write_file(work,"mapping-export.json",c.encode(subset))
                w["run"]([sys.executable,exporter,"--editorial",editorial,"--mapping",work/"mapping-export.json","--output",work/"c13"],work/"export.log",fds,180)
                rows=w["validate_delivery"](work/"c13",mapping,[path])
                require(set(rows)=={gid},"SCRAPER_WRONG_GAME")
                batch=work/"c13"/rows[gid]["batch"]
                entry=c.decode(read_handoff(batch,"editorial.json",8*1024**2))["games"][gid]
                add=additions(row,entry,patch)
                if add is None:
                    attempts.append({"game":gid,"provider":p,"status":"TITLE_REVIEW","title":entry["metadata"].get("title","")})
                    continue
                for field in list(add["metadata"])+list(add["images"]):
                    origins[gid][field]=p
                for image in add["images"].values():
                    key=c.media_path(image)
                    raw=c.check_media(read_handoff(batch,key,c.MEDIA_LIMIT),image)
                    if key not in objects:
                        write_file(output/"objects",key,raw)
                        objects[key]=image
                    else:
                        require(objects[key]==image,"MEDIA_DESCRIPTOR_CONFLICT")
                patch["metadata"].update(add["metadata"])
                patch["images"].update(add["images"])
                attempts.append({"game":gid,"provider":p,"status":"ADDED" if any(add.values()) else "NO_NEW_FIELDS",
                                 "fields":sorted(list(add["metadata"])+list(add["images"]))})
            if any(patch.values()):
                patches[gid]={"resource_revision":rev,**patch}
        scanner()
        candidate=None
        if patches:
            doc={"schema":2,"library":nav.LIBRARY,"inventory_generation":mapping["generation"],"games":patches}
            raw=c.encode(doc)
            batch=output/"filtered"/c.digest(raw)
            write_file(batch,"editorial.json",raw)
            for image in objects.values():
                key=c.media_path(image)
                write_file(batch,key,c.check_media(read_handoff(output/"objects",key,c.MEDIA_LIMIT),image))
            result=build_editorial_candidate(lib,pinned_public_for(lib),output/"candidate",[batch])
            scanner()
            candidate=result["candidate"]
            # Final proof: no preexisting field, media, native row or other game changed.
            from gaming_manager_desktop_model import Library
            repaired=Library.load_verified(lib.baseline,pinned_public_for(lib),output/"candidate")
            require(repaired.resolver==lib.resolver and repaired.games.keys()==lib.games.keys(),"REPAIR_IDENTITY_CHANGED")
            for gid,row in lib.games.items():
                patch=patches.get(gid,{"metadata":{},"images":{}})
                require(repaired.games[gid]=={**row,**patch["metadata"],"images":{**row["images"],**patch["images"]}},"REPAIR_OVERWRITE")
        report={"previous_generation":expected,"selected":selected,"missing_total":len(candidates),
                "titles":{g:lib.games[g]["title"] for g in selected},
                "qualified_total":len(qualified),"queries":dict(used),"stopped":sorted(stopped),
                "credential_ready":ready,"attempts":attempts,"origins":{g:origins[g] for g in patches},
                "candidate":candidate,"changed":len(patches),"published":False}
        write_file(output,"report.json",c.encode(report))
        return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state",required=True,type=Path)
    args=parser.parse_args()
    from gaming_manager_workspace import read
    from gaming_manager_desktop_model import Library
    doc=read(args.state)
    lib=Library.load(doc["dist"],doc["ref"],doc["public-key"],doc["stage"],doc["database"])
    rows=plan(lib)
    base=worker_base(doc["database"])
    config=base/"gamingcloud.ini"
    budgets=policy(policy_path()) if policy_path().exists() else {}
    availability={p:{"authorized":p in budgets,"credentials_configured":credential_ready(config,p),
                     "max_queries":budgets.get(p,0)} for p in PROVIDERS}
    print(json.dumps({"games":len(lib.games),"missing":len(rows),"qualified":sum(r["qualified"] for r in rows),
                      "providers":availability,
                      "by_platform":dict(Counter(r["platform"] for r in rows)),
                      "by_field":dict(Counter(f for r in rows for f in r["missing"])),"rows":rows},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
