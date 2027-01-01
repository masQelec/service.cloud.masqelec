"""One explicitly requested ScreenScraper query, with isolated C13 candidate."""
import os
from pathlib import Path
import re
import subprocess
import sys
import fcntl
import stat

from lib import gaming_catalog as c, gaming_navigation as nav
from lib.gaming_catalog_runtime import read_handoff
from gaming_import_transfer import private_dir, lock, lease_fds
from gaming_remote_qualification import discover, STATE, DirectRead
from gaming_manager import editorial_mapping, safe_output, require_stable_mount, direct_scan, identities, build_editorial_candidate, direct_revision
from gaming_manager_timing import phase
from gaming_ubuntu_stage import write_file
from gaming_manager_operations import WORKER_FILES, require, pinned_public_for

def query_value(value):
    value=value.strip()
    if re.fullmatch(r"gameid=[1-9][0-9]{0,11}",value):
        return value
    require(0<len(value)<=200 and not any(ch in value for ch in "=") and
            not any(ord(ch)<32 for ch in value),"SCRAPE_QUERY_INVALID")
    return value

def check_scrape_mount(binding,root,path):
    """Same identity/account/process/cache fence as the producer, plus no nested
    mount or symlink for the selected ROM. Directory inode is observational only.
    The existing worker revision check still fences the actual file."""
    from gaming_remote_qualification import unescape_mount
    require_stable_mount(binding)
    target=binding.mount/path
    require(root.resolve(strict=True)==root and target.resolve(strict=True)==target,
            "SCRAPE_PATH_CHANGED")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields=line.split(" - ",1)[0].split()
        mounted=Path(unescape_mount(fields[4]))
        if mounted!=binding.mount and (mounted==root or root in mounted.parents) and (mounted==target or mounted in target.parents or mounted==root):
            raise ValueError("SCRAPE_NESTED_MOUNT")
    require(root.stat().st_dev==binding.mount.stat().st_dev and
            target.stat().st_dev==root.stat().st_dev,"SCRAPE_DEVICE_CHANGED")
    require_stable_mount(binding)


def selected_scrape(lib, expected, gid, query, worker, output, *, automatic=False):
    if automatic:
        require(query is None,"AUTOMATIC_QUERY_FORBIDDEN")
        from gaming_ubuntu_stage import validate_baseline
        _, historical, _ = validate_baseline(lib.baseline,pinned_public_for(lib))
        require(gid not in historical["games"],"AUTOMATIC_EXISTING_GAME")
        require(gid in lib.games and not lib.games[gid]["images"] and
                not any(k in lib.games[gid] for k in nav.EDITORIAL),"AUTOMATIC_EDITED_GAME")
    else:
        query=query_value(query)
    require(lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    require(gid in lib.games,"GAME_NOT_FOUND")
    row=lib.games[gid]
    require(gid in lib.resolver,"NATIVE_SCRAPE_UNSUPPORTED")
    path=lib.resolver[gid]
    require(path.startswith("roms/") and row["platform"]!="ports","SCRAPE_SELECTED_ROM_REQUIRED")
    home=Path.home()
    base=home/"GitHub/gamingcloud-scraper/skyscraper"
    binary=Path("/usr/local/bin/Skyscraper")
    exporter=home/"GitHub/EmuELEC-Addon/tools/prepare-retrobat-editorial.py"
    worker=Path(worker).resolve(strict=True)
    require(worker.name=="gamingcloud-worker.py","WORKER_PATH")
    binding=discover()
    require_stable_mount(binding)
    safe_output(output,(binding.mount,base,*([lib.stage] if lib.stage else []),lib.baseline.repo,worker.parent))
    private_dir(output)
    tools=private_dir(output/"worker-tools")
    for name,digest in WORKER_FILES.items():
        raw=read_handoff(worker.parent,name,1024**2)
        require(c.digest(raw)==digest,"WORKER_SOURCE_PIN")
        write_file(tools,name,raw)
    import runpy
    w=runpy.run_path(str(tools/worker.name))
    require(row["platform"] not in w["EXCLUDED"],"SCRAPER_PLATFORM_NOT_QUALIFIED")
    require(w["file_sha"](binary)==w["BINARY_SHA"],"SCRAPER_BINARY_PIN")
    config=base/"gamingcloud.ini"
    w["inspect_config"](config)
    require(exporter.is_file(),"C13_EXPORTER_MISSING")
    helptext=subprocess.run([str(binary),"--help"],capture_output=True,check=True,timeout=30).stdout.decode(errors="replace")
    if not automatic: require("--query" in helptext,"SCRAPER_QUERY_UNSUPPORTED")
    mapping=editorial_mapping(lib)
    require(mapping["games"]=={p:{"gc_id":g,"resource_revision":lib.games[g]["resource_revision"]} for g,p in lib.resolver.items()},"MAPPING_CHANGED")
    root=binding.mount/"roms"
    private_dir(STATE)
    with lock(STATE):
        fd=os.open(base/"state/worker.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            info=os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid() and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,"WORKER_LOCK_UNSAFE")
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            fds=(*lease_fds(),fd)
            def fence():
                check_scrape_mount(binding,root,path)
                revision,remote_identity=direct_revision(DirectRead(binding),path,with_identity=True)
                require(revision==row["resource_revision"],"RESOURCE_CHANGED")
                stamp=w["revision"](root,path)
                require(stamp[0]==row["resource_revision"],"RESOURCE_CHANGED")
                return stamp,remote_identity
            check_scrape_mount(binding,root,path)
            info=root.stat()
            print(f"SCRAPE_MOUNT_ID={binding.mount_id}; PID={binding.pid}; DEVICE={info.st_dev}; ROMS_INODE_OBSERVED={info.st_ino}",flush=True)
            before=fence()
            require(before[0][0]==row["resource_revision"],"RESOURCE_CHANGED")
            cache=private_dir(output/"cache")
            gamelists=private_dir(output/"gamelists")
            media=private_dir(output/"media")
            platform=row["platform"]
            rom=binding.mount/path
            try:
                with phase("scrape_provider"):
                    w["run"]([binary,"-c",config,"-p",platform,"-s","screenscraper","-i",root/platform,
                      "-d",cache,"-g",gamelists,"-o",media,"-t","1",*([] if automatic else ["--query="+query]),rom],
                     output/"scrape.log",fds)
            except (ValueError,subprocess.SubprocessError) as exc:
                if automatic: raise ValueError("SCRAPER_PROVIDER_PROCESS_FAILED") from None
                raise
            require(fence()==before,"RESOURCE_CHANGED")
            caches=[d for d in (cache,cache/platform) if (d/"db.xml").is_file() and (d/"quickid.xml").is_file()]
            require(len(caches)==1,"SCRAPER_CACHE_UNAVAILABLE" if automatic else "SCRAPER_NO_MATCH_OR_CACHE")
            adapter=w["module"](tools/"prepare-skyscraper-editorial.py","r26_selected_adapter")
            editorial=output/"editorial"
            try:
                adapter.prepare(caches[0],root,platform,editorial,gameplay_verified=True)
            except ValueError as exc:
                if str(exc)=="No valid editorial records": raise ValueError("SCRAPER_NO_MATCH") from None
                raise
            idx=w["read_json"](editorial/"index.json")
            require(idx.get("schema")=="retrobat-editorial/1" and set(idx["games"])=={path},"SCRAPER_WRONG_GAME")
            subset={**mapping,"games":{path:mapping["games"][path]}}
            write_file(output,"mapping-export.json",c.encode(subset))
            try:
                with phase("scrape_c13_export"):
                    w["run"]([sys.executable,exporter,"--editorial",editorial,"--mapping",output/"mapping-export.json",
                      "--output",output/"c13"],output/"export.log",fds,180)
            except (ValueError,subprocess.SubprocessError):
                if automatic: raise ValueError("SCRAPER_EXPORT_PROCESS_FAILED") from None
                raise
            rows=w["validate_delivery"](output/"c13",mapping,[path])
            require(set(rows)=={gid},"SCRAPER_NO_MATCH")
            batch=output/"c13"/rows[gid]["batch"]
            require(fence()==before,"RESOURCE_CHANGED")
            result=build_editorial_candidate(lib,pinned_public_for(lib),output/"candidate",[batch])
            require(fence()==before,"RESOURCE_CHANGED")
            entry=c.decode(read_handoff(batch,"editorial.json",8*1024**2))["games"][gid]
            report={"game":gid,"query":query,"previous_generation":expected,"previous_title":row["title"],
                    "result_title":entry["metadata"].get("title",row["title"]),
                    "description":entry["metadata"].get("description",""),
                    "images":sorted(entry["images"]),"candidate":result["candidate"],"published":False}
            write_file(output,"report.json",c.encode(report))
            return report
        finally:
            os.close(fd)

def withdrawal_plan(lib, expected, gids, output):
    """Read-only plan; no manifest or tombstone is generated."""
    require(lib.stage is not None and lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    require(isinstance(gids,list) and 0<len(gids)<=nav.MAX_ENTRIES and len(set(gids))==len(gids)
            and all(g in lib.games for g in gids),"INVALID_GAME_SELECTION")
    require(all(g in lib.resolver for g in gids),"NATIVE_WITHDRAWAL_REQUIRES_MANIFEST_WORKFLOW")
    binding=discover()
    safe_output(output,(binding.mount,lib.stage,lib.baseline.repo))
    # No resource may be inferred solely from its filename. Shared archive
    # dependencies and historical generations remain protected.
    require_stable_mount(binding)
    private_dir(STATE)
    with lock(STATE):
        live=direct_scan(DirectRead(binding))
        require(identities(live)=={g:(p,lib.games[g]["resource_revision"]) for g,p in lib.resolver.items()},"RESOURCE_CHANGED")
        selected=set(gids)
        retained={image["sha256"] for gid,row in lib.games.items() if gid not in selected for image in row["images"].values()}
        rows=[{"game":g,"title":lib.games[g]["title"],"path":lib.resolver[g],
               "resource_revision":lib.games[g]["resource_revision"],
               "media":[{"role":role,"sha256":i["sha256"],"shared":i["sha256"] in retained}
                        for role,i in sorted(lib.games[g]["images"].items())]} for g in sorted(gids)]
        require_stable_mount(binding)
        require(identities(direct_scan(DirectRead(binding)))==identities(live),"RESOURCE_CHANGED")
        report={"generation":expected,"selected":rows,"status":"REVIEW_ONLY",
                "blocker":"SIGNED_TOMBSTONES_AND_DEPENDENCY_CLOSURE_REQUIRED",
                "deleted":0,"published":False}
        private_dir(output)
        write_file(output,"report.json",c.encode(report))
        return report
