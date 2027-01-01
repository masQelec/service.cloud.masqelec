"""E6-A5 Cloud producer. Offline, independent of automatic O13 delivery."""
import collections
import fcntl
import hmac
import os
from pathlib import Path
import shutil
import stat
from . import gaming_runtime_evidence_export as ex
from . import gaming_port_calibration_wire as w
from . import gaming_port_calibration_capture as capture
from .rclone_two_mount_journal import _private_dir, _sync

OUTBOX = "runtime-calibration-outbox-v1"
LIMIT = 64
TOTAL = 128 * 1024**2
WIDTH = 100_000_000

def parent_binding(parent_raw, credential):
    eid, parent = ex.verify(parent_raw, credential)
    p = parent["provenance"]
    identity = dict(producer_id=p["producer_id"], key_id=p["key_id"],
        parent_evidence_id=eid, parent_report_sha256=parent["report_sha256"],
        parent_envelope_sha256=w.sha(parent_raw), target=parent["report"]["identity"]["target"])
    return identity, parent

def make(parent_raw, body, credential):
    identity, parent = parent_binding(parent_raw, credential)
    w.need(body["identity"] == identity, "PARENT_BINDING")
    w.validate(body, parent, parent_raw)
    _, _, secret = ex.credentials(credential)
    raw = ex.canonical(dict(body=body, mac=w.mac(w.DOMAIN, body, secret)))
    w.need(len(raw) <= w.MAX_BYTES, "SIZE")
    return w.sha(w.ID_DOMAIN + ex.canonical(identity)), raw

def verify(raw, parent_raw, credential):
    env = w.obj(ex.decode(raw, w.MAX_BYTES), "body mac")
    eid, expected = make(parent_raw, env["body"], credential)
    w.need(hmac.compare_digest(raw, expected), "HMAC_OR_BYTES")
    return eid, env["body"]

def verify_receipt(ack, raw, parent_raw, credential, receiver):
    eid, body = verify(raw, parent_raw, credential)
    _, _, secret = ex.credentials(credential)
    expected = w.make_ack(receiver, eid, body, raw, secret)
    w.need(type(ack) is bytes and len(ack) <= 4096 and hmac.compare_digest(ack, expected), "ACK")
    return ex.decode(ack, 4096)["body"]

def metric(name, value=None, coverage=0, confidence=None, method=None):
    source, scope = w.METRICS[name]
    return dict(id=name, source=source, scope=scope, value=value,
        coverage_ns=coverage, confidence_ppm=confidence, method=method,
        classification="UNKNOWN" if value is None else "ESTIMATED" if method else "OBSERVED")

def from_report(parent_raw, credential, scenario, origin_ns, resources, *, artifacts=()):
    """Map only real O12 observations. Never relabel TCP/context BIOs as logical reads.
    O12 does not establish full capture, exact remote bytes, or game cache hits.
    """
    identity, parent = parent_binding(parent_raw, credential)
    report = parent["report"]
    dur = report["duration_ns"]
    w.integer(dur, 1, 900_000_000_000)
    w.integer(origin_ns)
    obs = report.get("observations", {})
    windows = obs.get("trace_windows", [])
    reads = obs.get("foreground_context_reads", [])
    image = report["identity"]
    block = image["block_bytes"]
    coverage = sum(r["end_ns"]-r["start_ns"] for r in windows)
    demand = collections.Counter()
    for r in reads:
        t = r["t_ns"]
        if not 0 <= t < dur:
            continue
        off, left = r["offset_bytes"], r["length_bytes"]
        while left:
            n = min(left, block - off % block)
            demand[(t//WIDTH, off//block)] += n
            off += n; left -= n
    omitted_tail = sum(not 0 <= r["t_ns"] < dur for r in reads)
    limited = len(demand) > 16384
    # No silent truncation: whole demand summary withheld if quota exceeded.
    block_rows = [] if limited else [[i,j,n] for (i,j),n in sorted(demand.items())]
    metrics = {k:metric(k) for k in w.METRICS}
    if windows and coverage and reads:
        metrics["loop_read_bytes"] = metric("loop_read_bytes",
            sum(r["length_bytes"] for r in reads), coverage, 1000000)
    flags = {"UNOBSERVABLE", "UNATTRIBUTED", "CLOCK_UNCERTAIN"}
    if obs.get("discarded_trace_windows",0)>obs.get("unverified_tail_windows",0) or report["dropped_events"]:
        flags.add("TRACE_LOSS")
    if limited or omitted_tail or obs.get("sample_limit_reached") or obs.get("vfs_range_limit_reached"):
        flags.add("CAPTURE_LIMIT")
    aborted = report["outcome"] != "STOPPED"
    if aborted: flags.add("ABORTED")
    b = dict(schema="port-calibration/1", identity=identity, scenario=scenario,
        clock=dict(origin_monotonic_ns=origin_ns,duration_ns=dur,clock_id="MONOTONIC"),
        metrics=[metrics[k] for k in sorted(metrics)],
        windows=dict(series=[],block_demand=dict(
            source="LOOP" if block_rows else "NONE",
            classification="OBSERVED" if block_rows else "UNKNOWN",
            confidence_ppm=1000000 if block_rows else None,method=None,rows=block_rows)),
        quality=dict(capture_state="ABORTED" if aborted else "PARTIAL",
            trace_lost_events=None,counter_resets=None,
            omitted_records=len(demand)+omitted_tail if limited else omitted_tail or None,
            clock_error_ns=None,flags=sorted(flags)),
        resources=resources,
        outcome=dict(state="ABORTED" if aborted else "COMPLETED",
            abort_reason="OTHER" if aborted else None,rollback="UNKNOWN",validated=False),
        artifacts=sorted(artifacts,key=lambda a:a["sha256"]))
    w.validate(b,parent,parent_raw)
    return b

def persist(profile, raw, parent_raw, credential):
    """Private immutable sidecar, bounded inventory and atomic no-overwrite publication."""
    eid, body = verify(raw, parent_raw, credential)
    root = ex.private_profile(profile)/OUTBOX
    try:
        root.mkdir(mode=0o700); _sync(root.parent)
    except FileExistsError: pass
    _private_dir(root)
    lock = os.open(root/".lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(lock)
        w.need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid()
               and stat.S_IMODE(st.st_mode)==0o600,"LOCK")
        fcntl.flock(lock,fcntl.LOCK_EX)
        path=root/("calibration-"+body["identity"]["parent_evidence_id"]+".json")
        pending=root/(".pending-"+body["identity"]["parent_evidence_id"]+".json")
        if os.path.lexists(path):
            w.need(hmac.compare_digest(ex.private_read(path,w.MAX_BYTES),raw),"CONFLICT")
            if os.path.lexists(pending):
                w.need(ex.private_read(pending,w.MAX_BYTES)==raw,"PENDING_CONFLICT")
                pending.unlink()
            _sync(root); return eid,"EXISTS"
        count=total=0
        for p in root.iterdir():
            if p.name==".lock" or p==pending: continue
            w.need(p.name.startswith("calibration-") and p.name.endswith(".json")
                   and ex.HEX.fullmatch(p.name[12:-5]),"OUTBOX_ENTRY")
            data=ex.private_read(p,w.MAX_BYTES); count+=1; total+=len(data)
            w.need(count<=LIMIT and total<=TOTAL,"QUOTA")
        w.need(count<LIMIT and total+len(raw)<=TOTAL and
            shutil.disk_usage(root).free>=ex.MIN_FREE+len(raw),"QUOTA")
        if os.path.lexists(pending):
            previous=ex.private_read(pending,w.MAX_BYTES)
            w.need(raw.startswith(previous),"PENDING_CONFLICT")
            if previous!=raw:
                pending.unlink(); _sync(root)
        if not os.path.lexists(pending): ex._write_new(pending,raw)
        fd=os.open(pending,os.O_RDONLY|os.O_NOFOLLOW)
        try: os.fsync(fd)
        finally: os.close(fd)
        _sync(root)
        os.link(pending,path,follow_symlinks=False); _sync(root)
        pending.unlink(); _sync(root)
        return eid,"EXPORTED"
    finally:
        os.close(lock)

ENABLE = "squashfs-calibration-enable-v1"
MAX_SESSION_NS = 900_000_000_000
SAMPLE_INTERVAL_NS = 1_000_000_000

def _cpu():
    with Path("/proc/stat").open() as stream:
        fields = stream.readline(4096).split()
    if not fields or fields[0] != "cpu" or len(fields) < 9:
        return None
    n = [int(x) for x in fields[1:9]]
    return sum(n), n[3]+n[4]

def _interface(name):
    if not isinstance(name,str) or not __import__("re").fullmatch(r"[A-Za-z0-9_.-]{1,15}",name):
        return None
    p=Path("/sys/class/net")/name
    if not (p/"device").exists(): return None
    return tuple(int((p/"statistics"/k).read_text().strip()) for k in ("rx_bytes","tx_bytes"))

class Session:
    """Bounded, common baseline/instrumented device sampling, no active network I/O."""
    def __init__(self, recorder, scenario, resources, interface, *, clock=None, cpu=_cpu, net=_interface, health=capture.health):
        self.recorder=recorder; self.scenario=scenario; self.resources=resources
        self.interface=interface; self.clock=clock or recorder.clock; self.cpu=cpu; self.net=net
        self.samples=[]; self.reset=0; self.limited=False
        self.health=health; self.capture=capture.Capture(); self.abort=None
    def tick(self, force=False):
        try:
            if self.abort: return
            now=self.clock()
            if now-self.recorder.origin>MAX_SESSION_NS or len(self.samples)>=901:
                self.limited=True; self.abort="CAPTURE_LIMIT"; return
            if self.samples and not force and now-self.samples[-1][0]<SAMPLE_INTERVAL_NS: return
            def safe(fn):
                try: return fn()
                except (OSError,ValueError,TypeError): return None
            resources=safe(self.health)
            self.samples.append((now,safe(self.cpu),safe(lambda:self.net(self.interface)),resources))
            if resources:
                self.abort=capture.abort_reason(resources)
        except Exception:
            self.limited=True
    def enrich(self, body):
        # Keep coverage actual and conservative; counter reset breaks continuity.
        # Read timestamp sampled before the counters; no claim exact sub-ms correlation.
        metrics={m["id"]:m for m in body["metrics"]}
        for ix,names in ((1,("cpu_mpercent",)),(2,("interface_rx_bytes","interface_tx_bytes"))):
            totals=[0,0]; cov=0
            for a,b in zip(self.samples,self.samples[1:]):
                x,y=a[ix],b[ix]
                if x is None or y is None: continue
                if any(v<u for u,v in zip(x,y)) or b[0]<=a[0]:
                    self.reset+=1; continue
                elapsed=b[0]-a[0]
                delta=[v-u for u,v in zip(x,y)]
                if ix==1 and (delta[0]<=0 or delta[1]>delta[0]): continue
                for j,v in enumerate(delta): totals[j]+=v
                cov+=elapsed
            if cov and cov<=body["clock"]["duration_ns"]:
                if ix==1:
                    metrics[names[0]]=metric(names[0],(totals[0]-totals[1])*100000//totals[0],cov,1000000)
                else:
                    for j,k in enumerate(names): metrics[k]=metric(k,totals[j],cov,1000000)
        # Samples are not continuous monitoring. Use estimates with explicit method;
        # never grant full observed coverage to sampled peaks or PSI averages.
        for k in ("memory_used_bytes","temperature_mc","io_pressure_ppm"):
            values=[(r[0],r[3][k]) for r in self.samples
                    if r[3] is not None and r[3].get(k) is not None]
            if len(values)>=2:
                cov=min(body["clock"]["duration_ns"],values[-1][0]-values[0][0])
                if cov>0:
                    metrics[k]=metric(k,max(v for _,v in values),cov,500000,"sampled-maximum")
        body["metrics"]=[metrics[k] for k in sorted(metrics)]
        q=body["quality"]
        q["counter_resets"]=self.reset
        if self.capture.limited:
            self.limited=True
            self.abort=self.abort or "CAPTURE_LIMIT"
        if self.abort:
            if self.abort=="TRACE_OVERFLOW":
                q["flags"]=sorted(set(q["flags"])|{"TRACE_LOSS"})
            if self.abort=="CAPTURE_LIMIT":
                q["flags"]=sorted(set(q["flags"])|{"CAPTURE_LIMIT"})
            q["capture_state"]="ABORTED"
            q["flags"]=sorted(set(q["flags"])|{"ABORTED"})
            body["outcome"].update(state="ABORTED",abort_reason=self.abort,rollback="UNKNOWN")
        if self.reset: q["flags"]=sorted(set(q["flags"])|{"COUNTER_RESET"})
        if self.limited: q["flags"]=sorted(set(q["flags"])|{"CAPTURE_LIMIT"})
        return body

def start(owner,state,recorder,reference):
    """Additional opt-in. A unique single-use marker is consumed by one reservation.
    No marker, no E6 measurements, no sidecar, no change to legacy behavior.
    """
    from . import quiesce as q
    try:
        if not os.path.lexists(owner.root/ENABLE): return None
        row=ex.decode(ex.private_read(owner.root/ENABLE,8192),8192)
        w.obj(row,"boot descriptor_sha256 nonce scenario resources interface")
        w.need(row["boot"]==state["boot"] and row["descriptor_sha256"]==state["squashfs_digest"],"PILOT_PIN")
        w.digest(row["nonce"])
        import re
        w.need(type(row["interface"]) is str and re.fullmatch(r"[A-Za-z0-9_.-]{1,15}",row["interface"]),"INTERFACE")
        sc=row["scenario"]
        w.need((sc["mode"]=="BASELINE" and reference is None) or
               (sc["mode"] in ("INSTRUMENTED","OPTIMIZED") and reference==sc["reference_link_bps"]),"MODE")
        # Must already have an authorized legacy export; no key generation.
        pin=ex.opt_in(owner.root,state)
        key=ex.load_key(owner.profile)
        w.need(pin is not None and key["key_id"]==pin["key_id"] and ex.credentials(key)[2]!=bytes(range(32)),"EXPORT_PIN")
        # Validate scenario and resources against a short legitimate parent-shaped
        # report using the shared validator before any measurements.
        probe=dict(recorder.report,duration_ns=max(1,recorder.clock()-recorder.origin),outcome="STOPPED",instrumentation_error=False,
                   network_end_hint=recorder.report["network_hint"])
        p_raw=ex.make(probe,key)[1]
        from_report(p_raw,key,sc,recorder.origin,row["resources"])
        # Exclusive claim survives reboot; operator never reuses nonce.
        claims=ex.private_profile(owner.profile)/"runtime-calibration-claims-v1"
        try: claims.mkdir(mode=0o700); _sync(claims.parent)
        except FileExistsError: pass
        _private_dir(claims)
        w.need(sum(1 for _ in claims.iterdir())<64,"CLAIM_QUOTA")
        ex._write_new(claims/row["nonce"],ex.canonical(dict(boot=state["boot"],reservation=state["reservation"])))
        _sync(claims)
        session=Session(recorder,sc,row["resources"],row["interface"])
        session.tick(force=True)
        return session
    except Exception:
        return None

def finish(owner,state,session):
    """Only seal against the already committed legacy parent; never send."""
    try:
        key=ex.load_key(owner.profile)
        eid,parent=ex.make(session.recorder.report,key)
        actual=ex.private_read(owner.profile/ex.OUTBOX/("evidence-"+eid+".json"),ex.MAX_BYTES)
        w.need(actual==parent,"PARENT_NOT_COMMITTED")
        b=from_report(actual,key,session.scenario,session.recorder.origin,session.resources)
        b=session.enrich(b)
        try:
            b["artifacts"]=capture.retain(owner.profile,session.capture.items(session.samples,session.recorder.report))
        except (OSError,ValueError):
            b["quality"]["flags"]=sorted(set(b["quality"]["flags"])|{"CAPTURE_LIMIT"})
        _,raw=make(actual,b,key)
        result=persist(owner.profile,raw,actual,key)
        from . import quiesce as q
        try: q.write_state(owner.root,"runtime-calibration-status-v1",dict(reservation=state["reservation"],result=result[1],extension_id=result[0]))
        except Exception: pass
        return result
    except Exception:
        return None
