"""E6-A4 offline authenticated calibration sidecar; no transport or publication."""
import copy
import hashlib
import hmac
import sqlite3
from pathlib import Path

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_squashfs_manifest as sq, gaming_squashfs_verity as dv
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as release
import gaming_manager_port_profiler as pf
import gaming_manager_port_simulator as sim

MAX_BYTES = 2097152
MAX_INT = 2**63-1
DOMAIN = b"masqelec-port-calibration-v1\0"
ID_DOMAIN = b"masqelec-port-calibration-id-v1\0"
ACK_DOMAIN = b"masqelec-port-calibration-receipt-v1\0"
TARGETS = ("Amlogic-ng.arm", "Amlogic-ne.aarch64")
METRICS = dict(
    logical_read_bytes=("LOGICAL","PORT"), loop_read_bytes=("LOOP","IMAGE"),
    verity_read_bytes=("VERITY","IMAGE"), rclone_remote_bytes=("RCLONE","PORT"),
    interface_rx_bytes=("INTERFACE","DEVICE"), interface_tx_bytes=("INTERFACE","DEVICE"),
    useful_read_bps=("LOGICAL","PORT"), remote_read_bps=("RCLONE","PORT"),
    read_amplification_ppm=("DERIVED","PORT"), cache_hit_count=("LOGICAL","PORT"),
    cache_miss_count=("LOGICAL","PORT"), startup_latency_us=("MARKER","PORT"),
    transition_latency_us=("MARKER","PORT"), cpu_mpercent=("SYSTEM","DEVICE"),
    memory_used_bytes=("SYSTEM","DEVICE"), temperature_mc=("SYSTEM","DEVICE"),
    io_pressure_ppm=("SYSTEM","DEVICE"), multimedia_stall_count=("SERVICE","MULTIMEDIA"),
    tvheadend_error_count=("SERVICE","TVHEADEND"), save_integrity_failures=("INTEGRITY","PORT"))
FLAGS = "TRACE_LOSS COUNTER_RESET CAPTURE_LIMIT UNOBSERVABLE CLOCK_UNCERTAIN UNATTRIBUTED ABORTED".split()
ABORTS = "TRACE_OVERFLOW CAPTURE_LIMIT MEMORY_PRESSURE THERMAL_PRESSURE MULTIMEDIA_REGRESSION TVHEADEND_REGRESSION SAVE_DATA_RISK IDENTITY_MISMATCH MOUNT_CHANGE SERVICE_CHANGE OPERATOR_ABORT OTHER".split()


def need(ok, code):
    ex.require(ok, "CALIBRATION_"+code)


def obj(v, keys):
    need(type(v) is dict and set(v)==set(keys.split()), "FIELDS")
    return v


def integer(v, lo=0, hi=MAX_INT, nullable=False):
    need((nullable and v is None) or (type(v) is int and lo<=v<=hi), "INTEGER")
    return v


def label(v):
    need(type(v) is str and ex.LABEL.fullmatch(v), "LABEL")


def digest(v):
    need(type(v) is str and ex.HEX.fullmatch(v), "DIGEST")


def enum(v, values):
    need(type(v) is str and v in values, "ENUM")


def array(v, limit, minimum=0):
    need(type(v) is list and minimum<=len(v)<=limit, "ARRAY")
    return v


def ordered(keys):
    need(keys==sorted(set(keys)), "ORDER_OR_DUPLICATE")


def value(v, metric):
    lo, hi = {"temperature_mc":(-40000,150000), "cpu_mpercent":(0,100000),
              "io_pressure_ppm":(0,1000000)}.get(metric,(0,MAX_INT))
    integer(v,lo,hi)


def attribution(row, unknown=False):
    c=row["classification"]
    enum(c,("OBSERVED","ESTIMATED","UNKNOWN") if unknown else ("OBSERVED","ESTIMATED"))
    if c=="UNKNOWN":
        need(row["confidence_ppm"] is None and row["method"] is None,"UNKNOWN")
    else:
        integer(row["confidence_ppm"],0,1000000)
        if c=="ESTIMATED": label(row["method"])
        else: need(row["method"] is None,"METHOD")


def metric_id(row):
    enum(row["id"],METRICS)
    need((row["source"],row["scope"])==METRICS[row["id"]],"METRIC_SOURCE")
    return row["id"]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def mac(domain, body, secret):
    return hmac.new(secret,domain+ex.canonical(body),hashlib.sha256).hexdigest()


def validate(body, parent, parent_raw):
    obj(body,"schema identity scenario clock metrics windows quality resources outcome artifacts")
    need(body["schema"]=="port-calibration/1","SCHEMA")
    ident=obj(body["identity"],"producer_id key_id parent_evidence_id parent_report_sha256 parent_envelope_sha256 target")
    for k in ("producer_id","key_id"): label(ident[k])
    for k in ("parent_evidence_id","parent_report_sha256","parent_envelope_sha256"): digest(ident[k])
    enum(ident["target"],TARGETS)
    report=parent["report"]
    expected=dict(producer_id=parent["provenance"]["producer_id"],key_id=parent["provenance"]["key_id"],
                  parent_evidence_id=parent["evidence_id"],parent_report_sha256=parent["report_sha256"],
                  parent_envelope_sha256=sha(parent_raw),target=report["identity"]["target"])
    need(ident==expected,"PARENT_BINDING")
    s=obj(body["scenario"],"scenario_id replicate mode cache_state cache_basis workload_sha256 coexistence_sha256 reference_link_bps")
    label(s["scenario_id"]); integer(s["replicate"],1,64)
    enum(s["mode"],("BASELINE","INSTRUMENTED","OPTIMIZED")); enum(s["cache_state"],("COLD","WARM","UNKNOWN"))
    if s["cache_state"]=="UNKNOWN": need(s["cache_basis"] is None,"CACHE_BASIS")
    else: label(s["cache_basis"])
    digest(s["workload_sha256"]); digest(s["coexistence_sha256"]); integer(s["reference_link_bps"],1,10**10)
    c=obj(body["clock"],"origin_monotonic_ns duration_ns clock_id")
    integer(c["origin_monotonic_ns"]); d=integer(c["duration_ns"],1,900000000000)
    need(c["clock_id"]=="MONOTONIC" and d==report["duration_ns"],"CLOCK")
    ids=[]
    for row in array(body["metrics"],64):
        obj(row,"id source scope classification value coverage_ns confidence_ppm method")
        ids.append(metric_id(row)); attribution(row,True)
        coverage=integer(row["coverage_ns"],0,d)
        if row["classification"]=="UNKNOWN": need(row["value"] is None and coverage==0,"UNKNOWN")
        else:
            value(row["value"],row["id"]); need(coverage>0,"COVERAGE")
    ordered(ids)
    w=obj(body["windows"],"series block_demand")
    ids=[]; total=0
    for row in array(w["series"],32):
        obj(row,"id source scope width_ns classification confidence_ppm method first_index cells")
        metric_id(row); attribution(row)
        width=integer(row["width_ns"]); need(width in (100000000,1000000000,5000000000),"WIDTH")
        ids.append((row["id"],row["source"],row["scope"],width))
        first=integer(row["first_index"]); cells=array(row["cells"],9000,1); total+=len(cells)
        need(total<=18000 and (first+len(cells)-1)*width<d,"WINDOW_LIMIT")
        for i,cell in enumerate(cells,first):
            array(cell,2,2); v,coverage=cell
            integer(coverage,0,min(width,d-i*width))
            need((v is None)==(coverage==0),"WINDOW_UNKNOWN")
            if v is not None: value(v,row["id"])
    ordered(ids)
    b=obj(w["block_demand"],"source classification confidence_ppm method rows")
    enum(b["source"],("LOGICAL","LOOP","NONE")); attribution(b,b["source"]=="NONE")
    rows=array(b["rows"],16384); ids=[]
    if b["source"]=="NONE": need(b["classification"]=="UNKNOWN" and not rows,"DEMAND_UNKNOWN")
    else:
        ri=report["identity"]; count=(ri["image_bytes"]+ri["block_bytes"]-1)//ri["block_bytes"]
        for row in rows:
            array(row,3,3); i,j,n=row
            integer(i,0,(d-1)//100000000); integer(j,0,count-1); integer(n,1)
            ids.append((i,j))
        ordered(ids)
    q=obj(body["quality"],"capture_state trace_lost_events counter_resets omitted_records clock_error_ns flags")
    enum(q["capture_state"],("COMPLETE","PARTIAL","ABORTED"))
    flags=array(q["flags"],16)
    for f in flags: enum(f,FLAGS)
    ordered(flags)
    for k,f in (("trace_lost_events","TRACE_LOSS"),("counter_resets","COUNTER_RESET"),("omitted_records","CAPTURE_LIMIT")):
        n=integer(q[k],nullable=True)
        if n: need(f in flags and q["capture_state"]!="COMPLETE","QUALITY_COUNT")
    integer(q["clock_error_ns"],nullable=True)
    if q["capture_state"]=="COMPLETE":
        need(all(q[k]==0 for k in ("trace_lost_events","counter_resets","omitted_records"))
             and q["clock_error_ns"] is not None and set(flags)<={"UNOBSERVABLE","UNATTRIBUTED"},"QUALITY_COMPLETE")
    r=obj(body["resources"],"cpu_cores memory_budget_bytes cache_budget_bytes minimum_free_bytes")
    integer(r["cpu_cores"],1,256,True)
    for k in ("memory_budget_bytes","cache_budget_bytes","minimum_free_bytes"): integer(r[k],nullable=True)
    o=obj(body["outcome"],"state abort_reason rollback validated")
    enum(o["state"],("COMPLETED","ABORTED")); enum(o["rollback"],("NOT_REQUIRED","PASS","FAIL","UNKNOWN"))
    need(o["validated"] is False and (o["state"]=="ABORTED")== (q["capture_state"]=="ABORTED"),"OUTCOME")
    if o["state"]=="ABORTED": enum(o["abort_reason"],ABORTS)
    else: need(o["abort_reason"] is None,"ABORT_REASON")
    ids=[]; size=0
    for a in array(body["artifacts"],16):
        obj(a,"kind format sha256 size_bytes"); enum(a["kind"],("TRACE","COUNTERS","MARKERS","SYSTEM","OTHER"))
        enum(a["format"],("RAW","UTF8_TEXT","CANONICAL_NDJSON")); digest(a["sha256"]); ids.append(a["sha256"])
        size+=integer(a["size_bytes"],1,134217728)
    ordered(ids); need(size<=134217728,"ARTIFACT_QUOTA")
    return body


def authenticate(raw, parent_raw, credentials, pins):
    env=obj(ex.decode(raw,MAX_BYTES),"body mac")
    eid,parent=pe.authenticate(parent_raw,credentials,pins)
    p=parent["provenance"]; _,_,secret=ex.credentials(credentials[p["producer_id"],p["key_id"]])
    digest(env["mac"])
    need(hmac.compare_digest(env["mac"],mac(DOMAIN,env["body"],secret)),"HMAC")
    body=validate(env["body"],parent,parent_raw)
    return sha(ID_DOMAIN+ex.canonical(body["identity"])),body,parent,secret


def make_ack(receiver, extension_id, body, raw, secret):
    label(receiver)
    i=body["identity"]
    a=dict(schema="port-calibration-receipt/1",receiver_id=receiver,producer_id=i["producer_id"],
           key_id=i["key_id"],parent_evidence_id=i["parent_evidence_id"],extension_id=extension_id,
           extension_sha256=sha(raw),status="DURABLY_IMPORTED")
    return ex.canonical(dict(body=a,mac=mac(ACK_DOMAIN,a,secret)))


def verify_ack(raw, receiver, extension, parent_raw, credentials, pins):
    """Verify exact separate receipt against the authenticated original bytes."""
    ext,body,_,secret=authenticate(extension,parent_raw,credentials,pins)
    need(type(raw) is bytes and len(raw)<=4096 and hmac.compare_digest(raw,make_ack(receiver,ext,body,extension,secret)),"ACK")
    return ex.decode(raw,4096)["body"]


def parent_row(db,eid):
    row=db.execute("SELECT report_sha,raw FROM evidence WHERE id=?",(eid,)).fetchone()
    need(row is not None,"PARENT_NOT_IMPORTED")
    return row


def import_sidecar(folder, raw, credentials, pins, *, receiver_id):
    # Preflight read only. No schema creation/ACK on malformed, unknown or missing parents.
    env=obj(ex.decode(raw,MAX_BYTES),"body mac")
    obj(env["body"],"schema identity scenario clock metrics windows quality resources outcome artifacts")
    ident=obj(env["body"]["identity"],"producer_id key_id parent_evidence_id parent_report_sha256 parent_envelope_sha256 target")
    eid=ident["parent_evidence_id"]; digest(eid); label(receiver_id)
    path=pe.private_dir(folder)/pe.DB
    need(path.exists(),"PARENT_NOT_IMPORTED"); pe.check_file(path)
    for suffix in ("-journal","-wal","-shm"):
        side=Path(str(path)+suffix)
        if side.exists() or side.is_symlink(): pe.check_file(side)
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    try: parent_digest,parent_raw=parent_row(db,eid)
    finally: db.close()
    ext,body,parent,secret=authenticate(raw,parent_raw,credentials,pins)
    need(parent_digest==parent["report_sha256"],"PARENT_CORRUPT")
    ack=make_ack(receiver_id,ext,body,raw,secret)
    with pe.ledger(folder) as db:
        need(parent_row(db,eid)==(parent_digest,parent_raw),"PARENT_CHANGED")
        db.execute("""CREATE TABLE IF NOT EXISTS calibration_sidecars (
            parent_id TEXT PRIMARY KEY, extension_id TEXT UNIQUE NOT NULL, raw BLOB NOT NULL,
            ack BLOB NOT NULL, received_at TEXT NOT NULL)""")
        row=db.execute("SELECT extension_id,raw,ack FROM calibration_sidecars WHERE parent_id=?",(eid,)).fetchone()
        if row is not None:
            need(row==(ext,raw,ack),"CONFLICT")
        else:
            count,total=db.execute("SELECT count(*),coalesce(sum(length(raw)+length(ack)),0) FROM calibration_sidecars").fetchone()
            need(count<pe.MAX_RECORDS and total+len(raw)+len(ack)<=pe.MAX_TOTAL,"QUOTA")
            db.execute("INSERT INTO calibration_sidecars VALUES (?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                       (eid,ext,raw,ack))
    return ack


def verified_sidecars(folder, credentials, pins, *, receiver_id):
    with pe.ledger(folder) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='calibration_sidecars'").fetchone():
            return []
        rows=[]
        for eid,ext,raw,ack in db.execute("SELECT parent_id,extension_id,raw,ack FROM calibration_sidecars ORDER BY parent_id"):
            parent_digest,parent_raw=parent_row(db,eid)
            actual,body,parent,secret=authenticate(raw,parent_raw,credentials,pins)
            need(actual==ext and parent_digest==parent["report_sha256"] and
                 make_ack(receiver_id,ext,body,raw,secret)==ack,"LEDGER_CORRUPT")
            rows.append((body,parent))
        return rows


def verify_artifact(reference, raw):
    need(type(raw) is bytes and len(raw)==reference["size_bytes"] and sha(raw)==reference["sha256"],"ARTIFACT_MISMATCH")
    return True


def evaluate(body):
    """Eligibility for analysis, never physical validation; no cross-layer sums."""
    q=body["quality"]; s=body["scenario"]; d=body["clock"]["duration_ns"]
    observed={r["id"]:r["value"] for r in body["metrics"] if r["classification"]=="OBSERVED"
              and r["coverage_ns"]==d and r["confidence_ppm"]==1000000}
    required={"logical_read_bytes","rclone_remote_bytes","remote_read_bps","cpu_mpercent","startup_latency_us","memory_used_bytes",
              "temperature_mc","io_pressure_ppm","multimedia_stall_count","tvheadend_error_count","save_integrity_failures"}
    reasons=[]
    if q["capture_state"]!="COMPLETE" or q["flags"] or q["clock_error_ns"] is None or q["clock_error_ns"]>100000000:
        reasons.append("CAPTURE_QUALITY")
    if s["cache_state"]=="UNKNOWN": reasons.append("CACHE_UNKNOWN")
    if any(v is None for v in body["resources"].values()): reasons.append("RESOURCE_BUDGET_UNKNOWN")
    if not required<=observed.keys() or (s["cache_state"]=="COLD" and not observed.get("remote_read_bps")): reasons.append("METRICS_UNKNOWN")
    if "rclone_remote_bytes" in observed and "remote_read_bps" in observed and observed["remote_read_bps"]!=observed["rclone_remote_bytes"]*10**9//d:
        reasons.append("REMOTE_RATE_INCONSISTENT")
    if any(observed.get(k,0)>0 for k in ("multimedia_stall_count","tvheadend_error_count","save_integrity_failures")):
        reasons.append("REGRESSION")
    if body["outcome"]["state"]!="COMPLETED" or body["outcome"]["rollback"] not in ("PASS","NOT_REQUIRED"):
        reasons.append("OUTCOME")
    demand=body["windows"]["block_demand"]
    if s["mode"]!="BASELINE":
        coverage=any(r["id"]=="logical_read_bytes" and r["classification"]=="OBSERVED" and
                     r["confidence_ppm"]==1000000 and r["width_ns"]==100000000 and r["first_index"]==0 and
                     sum(c[1] for c in r["cells"])==d for r in body["windows"]["series"])
        if coverage:
            series=next(r for r in body["windows"]["series"] if r["id"]=="logical_read_bytes" and r["classification"]=="OBSERVED" and r["confidence_ppm"]==1000000 and r["width_ns"]==100000000 and r["first_index"]==0 and sum(c[1] for c in r["cells"])==d)
            sums={}
            for i,_,n in demand["rows"]: sums[i]=sums.get(i,0)+n
            coverage=all(c[0]==sums.get(i,0) for i,c in enumerate(series["cells"])) and sum(c[0] for c in series["cells"])==observed.get("logical_read_bytes")
        if not coverage or demand["source"]!="LOGICAL" or demand["classification"]!="OBSERVED" or demand["confidence_ppm"]!=1000000 or not demand["rows"]:
            reasons.append("DEMAND_COVERAGE")
    # Raw availability is deliberately not inferred from authenticated references.
    logical=observed.get("logical_read_bytes"); remote=observed.get("rclone_remote_bytes")
    derived=dict(useful_read_bytes_s=None if logical is None else logical*10**9//d,
        remote_read_bytes_s=None if remote is None else remote*10**9//d,
        read_amplification_ppm=None if remote is None or not logical else remote*10**6//logical)
    return dict(eligible=not reasons,reasons=reasons,observed=observed,derived=derived,
                artifacts=[dict(sha256=a["sha256"],availability="PENDING") for a in body["artifacts"]],validated=False)


def optimize(folder, port, base, context, credentials, pins, *, receiver_id, reference_link_bps=100000000):
    """Reuse P6 identity and P4 model; immutable descriptor, unsigned proposals only."""
    integer(reference_link_bps,1,10**10)
    bindings=release.identities(port,base,context)
    records=verified_sidecars(folder,credentials,pins,receiver_id=receiver_id)
    result={}; size=base["image"]["bytes"]; tree=base["verity"]["tree_bytes"]
    for target,ident in bindings.items():
        groups={}; diagnostics=[]; budgets=[]; floors=[]
        for body,parent in records:
            if pe.binding(parent["report"])!=ident: continue
            e=evaluate(body); s=body["scenario"]
            diagnostics.append(dict(parent=parent["evidence_id"],quality=e))
            if not e["eligible"] or s["reference_link_bps"]!=reference_link_bps: continue
            budgets.append(body["resources"]["cache_budget_bytes"])
            floors.append(body["resources"]["minimum_free_bytes"])
            cfg=parent["report"]["configuration"]; profile=base["profiles"][target]
            if any(cfg[k]!=profile[p] for k,p in (("strategy","strategy"),("preload_bytes","preload_bytes"),
                    ("signed_background_bytes_s","background_bytes_s"),("adaptive","adaptive"))): continue
            group=(s["scenario_id"],s["workload_sha256"],s["coexistence_sha256"])
            groups.setdefault(group,{}).setdefault((s["cache_state"],s["mode"]),[]).append((body,e["observed"]))
        candidates=[]
        for group,cells in sorted(groups.items()):
            # Require independent comparable cold/warm baseline + instrumented
            # replicates. Conflicting replicate numbers never count twice.
            needed=[(c,m) for c in ("COLD","WARM") for m in ("BASELINE","INSTRUMENTED")]
            if any(len({b["scenario"]["replicate"] for b,_ in cells.get(k,[])})<3 or
                   len(cells.get(k,[]))!=len({b["scenario"]["replicate"] for b,_ in cells.get(k,[])}) for k in needed): continue
            good=True
            for c in ("COLD","WARM"):
                a={b["scenario"]["replicate"]:o for b,o in cells[c,"BASELINE"]}
                z={b["scenario"]["replicate"]:o for b,o in cells[c,"INSTRUMENTED"]}
                if len({b["scenario"]["cache_basis"] for m in ("BASELINE","INSTRUMENTED") for b,_ in cells[c,m]})!=1 or a.keys()!=z.keys() or any(z[i]["cpu_mpercent"]-a[i]["cpu_mpercent"]>3000 or
                    100*z[i]["startup_latency_us"]>105*a[i]["startup_latency_us"] for i in a): good=False
            if not good: continue
            cold=cells["COLD","INSTRUMENTED"]; resources=[b["resources"] for b,_ in cold]
            budget=min(r["cache_budget_bytes"] for r in resources)
            free=min(r["minimum_free_bytes"] for r in resources)
            if budget<size or any(o["memory_used_bytes"]>b["resources"]["memory_budget_bytes"] for b,o in cold): continue
            candidates.append((group,cold,budget,free))
        profile=pf.full(size); strategy="CONSERVATIVE_FALLBACK"; proposal=None
        row=sim.default_scenarios([target],reference_link_bps)["scenarios"][0]
        if budgets: row.update(storage_budget_bytes=min(budgets),storage_reserve_bytes=max(max(floors),4*1024**3))
        network=reference_link_bps*750//1000//8
        if candidates:
            _,cold,budget,free=candidates[0]
            current=base["profiles"][target]
            initial,remaining=dv.plan(size,current); remaining=set(remaining); rank={}
            for b,_ in cold:
                for window,block,_ in b["windows"]["block_demand"]["rows"]:
                    if block in remaining: rank[block]=min(rank.get(block,window),window)
            row.update(storage_budget_bytes=budget,storage_reserve_bytes=max(free,4*1024**3))
            network=min(network,min(o["remote_read_bps"] for _,o in cold))
            if rank and current["strategy"]!="PRELOAD_FULL" and current["background_bytes_s"]>0:
                profile=copy.deepcopy(current)
                priority=list(dict.fromkeys(sorted(rank,key=lambda b:(rank[b],b))+[b for b in current.get("background_priority_blocks",[]) if b in remaining]))[:4096]
                profile.update(background_priority_blocks=priority,validated=False)
                sq.profile(profile,size,allow_background_priority=True)
                pre,after=dv.plan(size,profile); need(pre==initial and set(after)==set(remaining),"PLAN_CHANGED")
                if priority!=current.get("background_priority_blocks",[]):
                    proposal=profile; strategy="OPTIMIZED_DRAFT"
        scenarios=[]
        for assumed in sim.default_scenarios([target],reference_link_bps)["scenarios"]:
            assumed.update(storage_budget_bytes=row["storage_budget_bytes"],storage_reserve_bytes=row["storage_reserve_bytes"])
            rate=min(network,max(0,assumed["link_bps"]*assumed["efficiency_permille"]//1000-assumed["competing_bps"])//8)
            cached=sim.scenario_check(assumed,[target],len(base["image"]["blocks"]))
            scenarios.append(dict(name=assumed["name"],assumed_rate_bytes_s=rate,model=sim.model_profile(size,profile,assumed,cached,rate)))
        result[target]=dict(state=strategy,profile=profile,proposal=proposal,scenarios=scenarios,
            simulation=sim.model_profile(size,profile,row,set(),network),
            storage=sim.storage(size,tree,row),recommendation="LOCAL_OR_USB" if sim.storage(size,tree,row)["status"]=="INSUFFICIENT" else "REVIEW_DRAFT",reference_link_bps=reference_link_bps,
            modeled_bytes_s=network,diagnostics=diagnostics,validated=False)
    descriptor=copy.deepcopy(base)
    changed=[t for t,r in result.items() if r["proposal"] is not None]
    for t in changed: descriptor["profiles"][t]=result[t]["proposal"]
    if changed: descriptor["profile_revision"]+=1
    sq.validate(descriptor,port)
    return dict(targets=result,descriptor_draft=descriptor,changed_targets=changed,validated=False,
                scope="OFFLINE_DRAFT_ONLY",storage_free_observed=False,
                eligible_for_signing=False,signed=False,published=False,image_rebuilt=False)

def main():
    """Explicit local preparation API; not registered with SSH or the real receiver."""
    import argparse
    import sys
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("store","credentials","pins"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--receiver-id",required=True)
    subs=p.add_subparsers(dest="action",required=True)
    imp=subs.add_parser("import-sidecar"); imp.add_argument("sidecar",type=Path)
    review=subs.add_parser("review")
    for name in ("dist","descriptor","public-key","context"):
        review.add_argument("--"+name,type=Path,required=True)
    review.add_argument("--reference-link-bps",type=int,default=100000000)
    a=p.parse_args()
    keys=pe.credentials_map(release.private_json(a.credentials,65536))
    pins=release.private_json(a.pins,1024**2)
    need(type(pins) is list and 0<len(pins)<=512,"PINS")
    # Public fixture credentials are for test APIs only, never the CLI.
    need(all(ex.credentials(k)[2]!=bytes(range(32)) for k in keys.values()),"FIXTURE_KEY_FORBIDDEN")
    if a.action=="import-sidecar":
        raw=ex.private_read(a.sidecar,MAX_BYTES)
        sys.stdout.buffer.write(import_sidecar(a.store,raw,keys,pins,receiver_id=a.receiver_id))
    else:
        ctx=release.private_json(a.context,8192)
        with a.public_key.open("rb") as stream: public=stream.read(8193)
        port,base=release.verified_base(a.dist,ctx,a.descriptor,public)
        result=optimize(a.store,port,base,ctx,keys,pins,receiver_id=a.receiver_id,reference_link_bps=a.reference_link_bps)
        sys.stdout.buffer.write(ex.canonical(result))


if __name__=="__main__":
    main()
