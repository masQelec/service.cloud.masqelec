"""Shared port-calibration/1 wire validator; no transport or activation."""
import hashlib
import hmac
from . import gaming_runtime_evidence_export as ex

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


def make_ack(receiver, extension_id, body, raw, secret):
    label(receiver)
    i=body["identity"]
    a=dict(schema="port-calibration-receipt/1",receiver_id=receiver,producer_id=i["producer_id"],
           key_id=i["key_id"],parent_evidence_id=i["parent_evidence_id"],extension_id=extension_id,
           extension_sha256=sha(raw),status="DURABLY_IMPORTED")
    return ex.canonical(dict(body=a,mac=mac(ACK_DOMAIN,a,secret)))


