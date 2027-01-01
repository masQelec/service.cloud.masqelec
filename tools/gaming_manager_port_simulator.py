#!/usr/bin/env python3
"""GM-R07-P4: deterministic scenario model; no runtime probes or authorization."""
import argparse
from pathlib import Path
import re

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import gaming_squashfs_adaptive as adaptive
import gaming_manager_port_analyzer as pa
import gaming_manager_port_profiler as pf

SCHEMA="gaming-manager-port-simulation/1"
SCENARIOS="gaming-manager-simulation-scenarios/1"
MAX_SCENARIOS=64


def require(ok, reason):
    native.require(ok,"SIMULATOR_"+reason)


def integer(value,lo,hi):
    return type(value) is int and lo<=value<=hi


def ceildiv(n,d):
    return (n+d-1)//d


def ms(n,rate):
    return 0 if not n else (ceildiv(n*1000,rate) if rate else None)


def default_scenarios(targets, reference=pf.REFERENCE_LINK_BPS):
    """Illustrative assumptions only; no platform speed or storage inferred."""
    require(integer(reference,1,10**12),"REFERENCE")
    rows=[]
    for target in sorted(targets):
        base={"target":target,"link_bps":reference,"efficiency_permille":750,
              "competing_bps":0,"media_idle_at_start":True,"background_idle_permille":1000,
              "cache_mode":"COLD","cached_block_runs":[],"verified_read_bytes_s":128*sq.MIB,
              "miss_latency_ms":10,"storage_budget_bytes":None,"storage_free_bytes":None,
              "storage_reserve_bytes":None,"max_preload_ms":None}
        rows.extend([dict(base,name="reference-cold"),
                     dict(base,name="reference-warm",cache_mode="WARM"),
                     dict(base,name="illustrative-slower-link",link_bps=max(1,reference//2)),
                     dict(base,name="illustrative-competing-traffic",competing_bps=reference//4,
                          background_idle_permille=500),
                     dict(base,name="local-media-active",media_idle_at_start=False,
                          background_idle_permille=0)])
    return {"schema":SCENARIOS,"scenarios":rows}


def scenario_check(row, targets, count):
    keys={"name","target","link_bps","efficiency_permille","competing_bps",
          "media_idle_at_start","background_idle_permille","cache_mode","cached_block_runs",
          "verified_read_bytes_s","miss_latency_ms","storage_budget_bytes","storage_free_bytes",
          "storage_reserve_bytes","max_preload_ms"}
    require(isinstance(row,dict) and set(row)==keys,"SCENARIO")
    require(isinstance(row["name"],str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,80}",row["name"])
            and isinstance(row["target"],str) and row["target"] in targets,"SCENARIO_ID")
    for key,lo,hi in (("link_bps",0,10**12),("efficiency_permille",0,1000),
                      ("competing_bps",0,10**12),("background_idle_permille",0,1000),
                      ("verified_read_bytes_s",1,10**12),("miss_latency_ms",0,600000)):
        require(integer(row[key],lo,hi),"SCENARIO_"+key.upper())
    for key in ("storage_budget_bytes","storage_free_bytes","storage_reserve_bytes","max_preload_ms"):
        require(row[key] is None or integer(row[key],0,2**53-1),"SCENARIO_"+key.upper())
    require(type(row["media_idle_at_start"]) is bool and row["cache_mode"] in ("COLD","WARM","PARTIAL"),
            "CACHE_MODE")
    require(isinstance(row["cached_block_runs"],list),"CACHE_RANGES")
    if row["cache_mode"]=="PARTIAL":
        cached=set(pf.expand(row["cached_block_runs"],count))
        require(0<len(cached)<count,"CACHE_PARTIAL")
    else:
        require(not row["cached_block_runs"],"CACHE_RANGES")
        cached=set(range(count)) if row["cache_mode"]=="WARM" else set()
    return cached


def storage(size,tree,row):
    budget,free,reserve=(row[k] for k in ("storage_budget_bytes","storage_free_bytes","storage_reserve_bytes"))
    # Mirror Cloud reservation: budget for full image; free floor includes tree.
    status="UNKNOWN"
    if budget is not None and budget<size:
        status="INSUFFICIENT"
    elif free is not None and free<size+tree+(reserve or 0):
        status="INSUFFICIENT"
    elif None not in (budget,free,reserve):
        status="PASS" if dv.admission(size,budget=budget,free=free,reserve=reserve+tree,allocated=0) else "INSUFFICIENT"
    return {"status":status,"image_budget_required_bytes":size,
            "minimum_free_bytes":size+tree,"free_with_reserve_required_bytes":None if reserve is None else size+tree+reserve,
            "allocated_credit_bytes":0}


def phase(size, order, cached, net_rate, row):
    missing=[i for i in order if i not in cached]
    logical=pf.unique_bytes(size,order)
    payload=pf.unique_bytes(size,missing)
    transfer=ms(payload,net_rate)
    read=ms(logical,row["verified_read_bytes_s"])
    latency=len(missing)*row["miss_latency_ms"]
    # Serial, illustrative model, not an actual rclone request count or bound.
    return {"logical_bytes":logical,"missing_image_payload_bytes":payload,
            "cached_logical_bytes":logical-payload,"missing_blocks":len(missing),
            "transfer_ms":transfer,"verified_read_ms":read,"assumed_miss_latency_ms":latency,
            "serial_estimate_ms":None if transfer is None else transfer+read+latency}


def model_profile(size,config,row,cached,net_rate):
    initial,remaining=dv.plan(size,config)
    pre=phase(size,initial,cached,net_rate,row)
    after=phase(size,remaining,cached,net_rate,row)
    cap=adaptive.background_cap(config)
    idle=row["background_idle_permille"]
    bg_time=None
    if not remaining:
        bg_status="NOT_NEEDED"
        bg_time=0
    elif cap==0:
        bg_status="NO_BACKGROUND_SCHEDULED"
    elif row["cache_mode"]=="WARM":
        # Actual runtime suspends speculative reads on full VFS hint.
        # This is not a claim that the remaining image is verified.
        bg_status="DEFERRED_FULL_VFS_HINT"
    elif not idle:
        bg_status="PAUSED_ASSUMED"
    elif after["serial_estimate_ms"] is None:
        bg_status="NO_NETWORK_CAPACITY"
    else:
        bg_status="ESTIMATED_IF_RUNNING"
        # The real pacing loop applies its cap per read, even for cached
        # blocks. Aggregate max would undercount mixed cache/miss workloads.
        elapsed=0
        for index in remaining:
            length=min(sq.BLOCK,size-index*sq.BLOCK)
            read=ms(length,row["verified_read_bytes_s"])
            cost=read if index in cached else read+ms(length,net_rate)+row["miss_latency_ms"]
            elapsed+=max(ms(length,cap),cost)
        bg_time=ceildiv(elapsed*1000,idle)
    return {"strategy":config["strategy"],"initial_blocks":len(initial),"remaining_blocks":len(remaining),
            "initial":pre,"remaining":after,"background_logical_cap_bytes_s":cap,
            "background_status":bg_status,"background_estimate_ms":bg_time,
            "foreground_stall_ms":None,"playability":"NOT_ESTABLISHED","validated":False}


def validate_draft(port,draft):
    require(isinstance(draft,dict) and draft.get("schema")==pf.SCHEMA
            and draft.get("eligible_for_signing") is False and draft.get("validated") is False
            and draft.get("signed") is False and draft.get("published") is False,"DRAFT")
    body=sq.validate(draft.get("descriptor_draft"),port)
    require(body["schema"]==sq.VERITY_SCHEMA and set(body["profiles"])==set(port["runtime_targets"]),"TARGETS")
    identity=draft.get("identity")
    require(isinstance(identity,dict),"IDENTITY")
    for key,value in (("port_id",port["port_id"]),("variant",port["variant"]),
                      ("resource_revision",port["revision"]),("engine",port["engine"]),
                      ("port_digest",body["port_digest"]),("image_sha256",body["image"]["sha256"]),
                      ("tree_sha256",body["verity"]["tree_sha256"]),("verity_root_hash",body["verity"]["root_hash"])):
        require(identity.get(key)==value,"BINDING_"+key.upper())
    require(native.valid_hash(draft.get("map_sha256")),"MAP_DIGEST")
    experiments=draft.get("experiments")
    require(isinstance(experiments,dict) and set(experiments)<=set(body["profiles"]),"EXPERIMENTS")
    for target,cfg in body["profiles"].items():
        require(cfg==pf.full(body["image"]["bytes"]),"SAFE_PROFILE")
        if target in experiments:
            item=experiments[target]
            require(isinstance(item,dict) and item.get("status")=="HEURISTIC_EXPERIMENT_ONLY"
                    and item.get("eligible_for_signing") is False,"EXPERIMENT")
            profile=sq.profile(item.get("profile"),body["image"]["bytes"],allow_background_priority=True)
            require(profile["strategy"]=="PRELOAD_PROGRESSIVE" and profile["validated"] is False,"EXPERIMENT_PROFILE")
    return body


def simulate(port,draft,scenarios=None,*,reference_link_bps=None):
    body=validate_draft(port,draft)
    ref=draft.get("reference_link_bps") if reference_link_bps is None else reference_link_bps
    require(integer(ref,1,10**12),"REFERENCE")
    targets=body["profiles"]
    size,tree=body["image"]["bytes"],body["verity"]["tree_bytes"]
    count=len(body["image"]["blocks"])
    if scenarios is None:
        scenarios=default_scenarios(targets,ref)
        source="ILLUSTRATIVE_DEFAULTS"
    else:
        source="OPERATOR_ASSUMPTIONS"
    require(isinstance(scenarios,dict) and set(scenarios)=={"schema","scenarios"}
            and scenarios["schema"]==SCENARIOS and isinstance(scenarios["scenarios"],list)
            and 0<len(scenarios["scenarios"])<=MAX_SCENARIOS,"SCENARIOS")
    rows=[]
    seen=set()
    for row in scenarios["scenarios"]:
        cached=scenario_check(row,targets,count)
        key=(row["target"],row["name"])
        require(key not in seen,"DUPLICATE_SCENARIO")
        seen.add(key)
        # Efficiency then a separate assumed competing payload-equivalent rate.
        effective=max(0,row["link_bps"]*row["efficiency_permille"]//1000-row["competing_bps"])//8
        target=row["target"]
        capacity=storage(size,tree,row)
        full=model_profile(size,targets[target],row,cached,effective)
        exp=draft["experiments"].get(target)
        prog=model_profile(size,exp["profile"],row,cached,effective) if exp else None
        stream_cfg=pf.full(size)
        stream_cfg.update(strategy="STREAM_CACHED",preload_bytes=0)
        stream=model_profile(size,stream_cfg,row,cached,effective)
        # Don't promote unqualified progressive or streaming to solve capacity/time.
        pre=full["initial"]["serial_estimate_ms"]
        max_wait=row["max_preload_ms"]
        if capacity["status"]=="INSUFFICIENT":
            recommendation="LOCAL_OR_USB_STORAGE"
        elif not row["media_idle_at_start"]:
            recommendation="DEFER_MEDIA_ACTIVE"
        elif pre is None:
            recommendation="LOCAL_OR_USB_NO_NETWORK_CAPACITY"
        elif max_wait is not None and pre>max_wait:
            recommendation="LOCAL_OR_USB_PRELOAD_LIMIT"
        elif capacity["status"]=="UNKNOWN":
            recommendation="HOLD_STORAGE_UNKNOWN"
        else:
            recommendation="PRELOAD_FULL_SCENARIO_FEASIBLE"
        rows.append({"target":target,"scenario":row["name"],"assumptions":row,
                     "effective_payload_bytes_s":effective,"storage":capacity,
                     "profiles":{"PRELOAD_FULL":full,"PRELOAD_PROGRESSIVE":prog,
                                 "STREAM_CACHED":stream},
                     "progressive_status":"EXPERIMENT_ONLY" if exp else "NO_P3_EXPERIMENT",
                     "stream_status":"HYPOTHETICAL_NO_FOREGROUND_EVIDENCE",
                     "recommendation":recommendation,"physical_validation":"PENDING"})
    return {"schema":SCHEMA,"identity":draft["identity"],
            "profile_revision":body["profile_revision"],"draft_sha256":native.sha(native.canonical(draft)),
            "reference_link_bps":ref,"scenario_source":source,
            "model":"SERIAL_PAYLOAD_LATENCY_VERIFIED_READ_AND_GATED_BACKGROUND",
            "results":sorted(rows,key=lambda x:(x["target"],x["scenario"])),
            "evidence_used_for_calibration":False,"validated":False,"signed":False,
            "published":False,"eligible_for_signing":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=Path,required=True)
    p.add_argument("--draft",type=Path,required=True)
    p.add_argument("--scenarios",type=Path)
    p.add_argument("--reference-link-bps",type=int)
    args=p.parse_args()
    result=simulate(pa.read_json(args.port),pa.read_json(args.draft),
                    pa.read_json(args.scenarios) if args.scenarios else None,
                    reference_link_bps=args.reference_link_bps)
    print(native.canonical(result).decode("utf-8"))


if __name__=="__main__":
    main()
