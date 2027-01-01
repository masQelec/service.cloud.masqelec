#!/usr/bin/env python3
"""GM-R07-P3: unsigned V2 profile drafts from verified local P2 maps."""
import argparse
import copy
from pathlib import Path

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
import gaming_manager_port_analyzer as pa
import gaming_manager_squashfs_map as sm

SCHEMA = "gaming-manager-port-profile-draft/1"
REFERENCE_LINK_BPS = pa.REFERENCE_LINK_BPS
EXPERIMENTAL_BACKGROUND_CAP = 4*sq.MIB
MAX_PRIORITY = 4096
MAX_EVIDENCE = 16


def require(ok, reason):
    native.require(ok, "PROFILER_"+reason)


def expand(runs, count):
    require(isinstance(runs,list) and len(runs)<=count, "RANGES")
    result=[]
    prev=-2
    for run in runs:
        require(isinstance(run,list) and len(run)==2 and
                all(type(x) is int for x in run), "RANGES")
        lo,hi=run
        require(prev+1<lo<=hi<count and lo>=0, "RANGES")
        result.extend(range(lo,hi+1))
        prev=hi
    return result


def unique_bytes(size, blocks):
    return sum(min(sq.BLOCK,size-i*sq.BLOCK) for i in blocks)


def full(size):
    return {"strategy":"PRELOAD_FULL","preload_bytes":size,"priority_blocks":[],
            "background_bytes_s":0,"read_ahead_mib":0,"read_chunk_mib":4,
            "read_streams":1,"adaptive":False,"validated":False}


def evidence_diagnostics(reports, identity, size, targets):
    """O12 partial reports only. Binding checks, NOT authenticated P5 import."""
    require(isinstance(reports,(list,tuple)) and len(reports)<=MAX_EVIDENCE, "EVIDENCE_LIMIT")
    result=[]
    seen=set()
    for doc in reports:
        require(isinstance(doc,dict) and doc.get("schema")=="gaming-runtime-evidence/1"
                and doc.get("role")=="MASTER" and doc.get("status")=="PARTIAL"
                and doc.get("validated") is False, "EVIDENCE_CONTRACT")
        bind=doc.get("identity")
        require(isinstance(bind,dict) and bind.get("target") in targets, "EVIDENCE_TARGET")
        for key in ("port_id","variant","resource_revision","port_digest","engine",
                    "image_sha256","verity_root_hash"):
            require(bind.get(key)==identity[key], "EVIDENCE_BINDING_"+key.upper())
        require(bind.get("image_bytes")==size and bind.get("block_bytes")==sq.BLOCK,
                "EVIDENCE_GEOMETRY")
        for key in ("descriptor_sha256","generation","manifest_digest"):
            require(native.valid_hash(bind.get(key)), "EVIDENCE_IDENTITY")
        require(type(bind.get("profile_revision")) is int and
                1<=bind["profile_revision"]<=2**53-1, "EVIDENCE_REVISION")
        coverage=doc.get("coverage")
        require(isinstance(coverage,dict) and coverage.get("scheduler_reads") is True
                and all(type(v) is bool for v in coverage.values()), "EVIDENCE_COVERAGE")
        require(type(doc.get("dropped_events")) is int and doc["dropped_events"]>=0
                and isinstance(doc.get("events"),list) and len(doc["events"])<=4096
                and type(doc.get("instrumentation_error")) is bool, "EVIDENCE_EVENTS")
        digest=native.sha(native.canonical(doc))
        if digest in seen:
            continue
        seen.add(digest)
        result.append({"sha256":digest,"target":bind["target"],
                       "source_profile_revision":bind["profile_revision"],
                       "status":"PARTIAL_DIAGNOSTIC_ONLY","events":len(doc["events"]),
                       "dropped_events":doc["dropped_events"],
                       "instrumentation_error":doc["instrumentation_error"],
                       "used_for_priorities":False})
    return sorted(result,key=lambda r:(r["target"],r["sha256"]))


def mapped_blocks(mapping, analysis, port, size):
    count=(size+sq.BLOCK-1)//sq.BLOCK
    require(isinstance(mapping,dict) and mapping.get("schema")==sm.SCHEMA
            and mapping.get("identity")==analysis["identity"]
            and mapping.get("image_bytes")==size and mapping.get("distribution_block_bytes")==sq.BLOCK
            and mapping.get("resource_hashes_verified") is True
            and mapping.get("validated") is False and mapping.get("signed") is False
            and mapping.get("published") is False, "MAP_BINDING")
    expected={r["path"]:r["bytes"] for r in port["entries"] if r["kind"]=="file"}
    files=mapping.get("files")
    require(isinstance(files,dict) and set(files)==set(expected), "MAP_FILES")
    require(mapping.get("startup_candidates")==analysis["startup"]["candidate_paths"], "MAP_HINTS")
    metadata=expand(mapping.get("metadata_block_ranges"),count)
    require(metadata and metadata[0]==0, "MAP_METADATA")
    by_file={}
    for path in sorted(files):
        row=files[path]
        require(isinstance(row,dict) and row.get("bytes")==expected[path], "MAP_FILE_SIZE")
        by_file[path]=expand(row.get("block_ranges"),count)
        extents=[]
        for key in ("data_extent","fragment_extent"):
            extent=row.get(key)
            if extent is not None:
                require(isinstance(extent,dict) and type(extent.get("offset")) is int
                        and type(extent.get("bytes")) is int and 0<=extent["offset"]<size
                        and 0<extent["bytes"]<=size-extent["offset"], "MAP_EXTENT")
                extents.append((extent["offset"],extent["bytes"]))
        require(row["block_ranges"]==sm.ranges(extents), "MAP_EXTENT_RANGES")
    # Prefer metadata then generic startup hints. Every block is counted once.
    initial=dict.fromkeys(metadata)
    for path in mapping["startup_candidates"]:
        initial.update(dict.fromkeys(by_file[path]))
    # Media hints are speculative; follow physical order within this category.
    # All other remaining blocks are visited by the existing Cloud planner.
    media=set()
    for path,blocks in by_file.items():
        if pa.classify(path)[0] in ("video","audio"):
            media.update(blocks)
    return list(initial),sorted(media-set(initial))


def generate(port, report, mapping, *, profile_revision=1,
             reference_link_bps=REFERENCE_LINK_BPS, background_cap_bytes_s=EXPERIMENTAL_BACKGROUND_CAP,
             evidence=()):
    analysis=pa.analyze(port,report,reference_link_bps=reference_link_bps)
    size=report["image"]["bytes"]
    count=len(report["image"]["blocks"])
    require(type(profile_revision) is int and 1<=profile_revision<=2**53-1, "REVISION")
    require(type(background_cap_bytes_s) is int and 0<=background_cap_bytes_s<=64*sq.MIB, "BACKGROUND_CAP")
    initial,media=mapped_blocks(mapping,analysis,port,size)
    targets=sorted(port["runtime_targets"])
    diagnostics=evidence_diagnostics(evidence,analysis["identity"],size,targets)
    image=copy.deepcopy(report["image"])
    # Local proposed immutable path. No upload or claim of remote existence.
    image["path"]=port["remote_root"]+"/"+image["sha256"]+"/game.squashfs"
    body={"schema":sq.VERITY_SCHEMA,"port_digest":analysis["identity"]["port_digest"],
          "image":image,"verity":copy.deepcopy(report["verity"]),
          "profile_revision":profile_revision,"profiles":{target:full(size) for target in targets}}
    sq.validate(body,port)
    cap=min(background_cap_bytes_s,reference_link_bps//8)
    enough=bool(mapping["startup_candidates"]) and cap>0 and 0<len(initial)<count and len(initial)<=MAX_PRIORITY
    experiments={}
    for target in targets:
        safe_initial,safe_remaining=dv.plan(size,body["profiles"][target])
        require(len(safe_initial)==count and not safe_remaining, "FULL_PLAN")
        if enough:
            cfg=full(size)
            cfg.update(strategy="PRELOAD_PROGRESSIVE",preload_bytes=unique_bytes(size,initial),
                       priority_blocks=list(initial),background_priority_blocks=media[:MAX_PRIORITY],
                       background_bytes_s=cap)
            sq.profile(cfg,size,allow_background_priority=True)
            test_body=dict(body,profiles={target:cfg})
            sq.validate(test_body,port)
            pre,after=dv.plan(size,cfg)
            require(tuple(initial)==pre and len(pre)+len(after)==count and
                    len(set(pre)|set(after))==count and
                    after[:len(cfg["background_priority_blocks"])]==tuple(cfg["background_priority_blocks"]),
                    "EXPERIMENTAL_PLAN")
            experiments[target]={"status":"HEURISTIC_EXPERIMENT_ONLY","profile":cfg,
                                 "initial_blocks":len(pre),"background_blocks":len(after),
                                 "eligible_for_signing":False}
    return {"schema":SCHEMA,"identity":analysis["identity"],
            "map_sha256":native.sha(native.canonical(mapping)),
            "reference_link_bps":reference_link_bps,
            "experimental_background_cap_bytes_s":cap,
            "editorial_state":"GENERATED","selection_reason":"NO_AUTHENTICATED_FOREGROUND_EVIDENCE",
            "descriptor_draft":body,"experiments":experiments,
            "heuristic_initial_blocks":initial,"heuristic_initial_bytes":unique_bytes(size,initial),
            "heuristic_media_blocks":media,"evidence_diagnostics":diagnostics,
            "storage_required_image_tree_bytes":size+report["verity"]["tree_bytes"],
            "storage_admission":"UNKNOWN","validated":False,"signed":False,"published":False,
            "eligible_for_signing":False}


def generate_bundle(port, directory, **kwargs):
    # Recompute the P2 map, not an externally supplied unauthenticated map.
    report=pa.read_json(Path(directory)/"report.json")
    mapping=sm.map_bundle(port,directory)
    require(pa.read_json(Path(directory)/"report.json")==report,"REPORT_CHANGED")
    return generate(port,report,mapping,**kwargs)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=Path,required=True)
    parser.add_argument("--build-dir",type=Path,required=True)
    parser.add_argument("--profile-revision",type=int,default=1)
    parser.add_argument("--reference-link-bps",type=int,default=REFERENCE_LINK_BPS)
    parser.add_argument("--background-cap-bytes-s",type=int,default=EXPERIMENTAL_BACKGROUND_CAP)
    parser.add_argument("--evidence",type=Path,action="append",default=[])
    args=parser.parse_args()
    require(len(args.evidence)<=MAX_EVIDENCE,"EVIDENCE_LIMIT")
    result=generate_bundle(pa.read_json(args.port),args.build_dir,profile_revision=args.profile_revision,
                           reference_link_bps=args.reference_link_bps,
                           background_cap_bytes_s=args.background_cap_bytes_s,
                           evidence=[pa.read_json(x) for x in args.evidence])
    print(native.canonical(result).decode("utf-8"))


if __name__=="__main__":
    main()
