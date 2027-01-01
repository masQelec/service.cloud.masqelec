"""R01-O12-C: immutable authenticated diagnostic envelopes, local outbox only."""
import fcntl
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat

from . import native_port_manifest as native
from . import gaming_runtime_evidence as evidence
from . import gaming_port_calibration_platform as platform
from . import quiesce as q
from .rclone_two_mount_journal import _private_dir, _sync, _write_new

SCHEMA = "gaming-runtime-evidence-export/1"
DOMAIN = b"masqelec-gaming-runtime-evidence-export-v1\0"
ID_DOMAIN = b"masqelec-gaming-runtime-evidence-id-v1\0"
ENABLE = "squashfs-evidence-export-enable-v1"
STATUS = "squashfs-evidence-export-status-v1"
KEY = "runtime-evidence-export-key-v1.json"
OUTBOX = "runtime-evidence-outbox-v1"
MAX_BYTES = evidence.MAX_BYTES + 16384
MAX_REPORTS = 64
MAX_TOTAL = 128 * 1024**2
MIN_FREE = 4 * 1024**3
HEX = re.compile(r"[a-f0-9]{64}")
LABEL = re.compile(r"[A-Za-z0-9_-]{1,64}")
FILE = re.compile(r"(evidence-|\.pending-)([a-f0-9]{64})\.json")
REPORT_SCHEMA = json.loads(Path(__file__).with_name("gaming_runtime_evidence_schema.json").read_text())


def require(ok, code="EVIDENCE_INVALID"):
    if not ok:
        raise ValueError(code)


def canonical(obj):
    return native.canonical(obj)


def decode(raw, limit):
    require(type(raw) is bytes and 0 < len(raw) <= limit, "EVIDENCE_SIZE")
    def unique(items):
        result = {}
        for k, v in items:
            require(k not in result, "EVIDENCE_DUPLICATE_KEY")
            result[k] = v
        return result
    def invalid(_):
        raise ValueError("EVIDENCE_NONFINITE")
    obj = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    require(canonical(obj) == raw, "EVIDENCE_NONCANONICAL")
    return obj


def matches(value, schema):
    """Only the fixed installed contract's small JSON Schema vocabulary.
    Unknown keywords fail closed. No general schema resolver or remote ref.
    """
    allowed = {"$schema","title","type","const","enum","minimum","maximum","minLength",
               "maxLength","pattern","minItems","maxItems","items","required","properties",
               "additionalProperties","anyOf","oneOf","allOf","if","then","else","not"}
    if not set(schema) <= allowed:
        raise ValueError("EVIDENCE_SCHEMA_UNSUPPORTED")
    types = {"object":dict, "array":list, "string":str, "integer":int,
             "boolean":bool, "null":type(None)}
    t = schema.get("type")
    if t == "number":
        if type(value) not in (int,float) or (type(value) is float and not math.isfinite(value)):
            return False
    elif t is not None and type(value) is not types[t]:
        return False
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        return False
    if "enum" in schema and not any(type(value) is type(v) and value == v for v in schema["enum"]):
        return False
    if type(value) in (int,float):
        if value < schema.get("minimum",value) or value > schema.get("maximum",value):
            return False
    if type(value) is str:
        if not schema.get("minLength",0) <= len(value) <= schema.get("maxLength",len(value)):
            return False
        if "pattern" in schema and not re.fullmatch(schema["pattern"],value):
            return False
    if type(value) is list:
        if not schema.get("minItems",0) <= len(value) <= schema.get("maxItems",len(value)):
            return False
        if "items" in schema and not all(matches(v,schema["items"]) for v in value):
            return False
    if type(value) is dict:
        if not set(schema.get("required",())) <= set(value):
            return False
        props = schema.get("properties",{})
        if schema.get("additionalProperties") is False and not set(value) <= set(props):
            return False
        if not all(matches(value[k],v) for k,v in props.items() if k in value):
            return False
    for key, test in (("anyOf", lambda n,total:n>0),("oneOf",lambda n,total:n==1),
                      ("allOf",lambda n,total:n==total)):
        if key in schema and not test(sum(matches(value,x) for x in schema[key]),len(schema[key])):
            return False
    if "if" in schema and not matches(value,schema.get("then" if matches(value,schema["if"]) else "else",{})):
        return False
    if "not" in schema and matches(value,schema["not"]):
        return False
    return True


def validate_report(report):
    require(matches(report, REPORT_SCHEMA), "EVIDENCE_REPORT_SCHEMA")
    require(len(canonical(report)) <= evidence.MAX_BYTES, "EVIDENCE_REPORT_SIZE")
    size = report["identity"]["image_bytes"]
    config = report["configuration"]
    require(size % 4096 == 0 and config["preload_bytes"] <= size
            and config["effective_background_cap_bytes_s"] <= config["signed_background_bytes_s"],
            "EVIDENCE_CONFIGURATION")
    duration = report["duration_ns"]
    block = evidence.BLOCK
    last = -1
    for seq, row in enumerate(report["events"]):
        require(row["seq"] == seq and last <= row["t_ns"] <= duration, "EVIDENCE_EVENT_ORDER")
        last = row["t_ns"]
        if row["kind"] == "scheduler_read":
            n, got = row["requested_bytes"], row["returned_bytes"]
            require(row["offset_bytes"]+n <= size and (got is None or got <= n)
                    and (row["result"] == "OK") == (got == n), "EVIDENCE_READ_GEOMETRY")
    if report["producer"] != "R01-O12-B2":
        return
    obs = report["observations"]
    require(obs.get("unverified_tail_windows",0) <= obs["discarded_trace_windows"],
            "EVIDENCE_TAIL_COUNT")
    windows = obs["trace_windows"]
    reads = obs["foreground_context_reads"]
    cursor, last = 0, -1
    for window in windows:
        start, end, count = window["start_ns"], window["end_ns"], window["reads"]
        require(last <= start <= end <= duration and cursor+count <= len(reads), "EVIDENCE_WINDOW")
        last = end
        ts = start-1000
        for row in reads[cursor:cursor+count]:
            off, length = row["offset_bytes"], row["length_bytes"]
            require(ts <= row["t_ns"] <= end+1000 and off+length <= size
                    and row["first_block"] == off//block
                    and row["last_block"] == (off+length-1)//block, "EVIDENCE_FOREGROUND_GEOMETRY")
            ts = row["t_ns"]
        cursor += count
    require(cursor == len(reads), "EVIDENCE_WINDOW_COUNT")
    last, ranges = -1, 0
    for sample in obs["samples"]:
        require(last <= sample["t_ns"] <= sample["tcp_sample_ns"] <= sample["vfs_sample_ns"] <= duration,
                "EVIDENCE_SAMPLE_ORDER")
        last = sample["vfs_sample_ns"]
        vfs = sample["vfs"]
        if vfs is None:
            continue
        total, end, full = 0, 0, []
        for pos,n in vfs["ranges"]:
            require(end <= pos and n > 0 and pos+n <= size, "EVIDENCE_VFS_GEOMETRY")
            end = pos+n
            total += n
            first, stop = (pos+block-1)//block, end//block
            if end == size and size % block:
                stop += 1
            if first < stop:
                full.append([first,stop])
        ranges += len(vfs["ranges"])
        require(total == vfs["covered_bytes"] and full == vfs["full_block_runs"] and ranges <= 2048,
                "EVIDENCE_VFS_COVERAGE")


def quality(report):
    obs = report.get("observations",{})
    events = report["events"]
    reads = [r for r in events if r["kind"] == "scheduler_read"]
    flags = ["PARTIAL_CAPTURE","NO_PHYSICAL_VALIDATION"]
    if report["dropped_events"]:
        flags.append("SCHEDULER_EVENT_LOSS")
    if report["instrumentation_error"]:
        flags.append("INSTRUMENTATION_ERROR")
    if report["outcome"] != "STOPPED":
        flags.append("SESSION_NOT_STOPPED")
    if any(r["result"] != "OK" for r in reads):
        flags.append("SCHEDULER_READ_FAILURE")
    for field in ("trace_unavailable","trace_cleanup_failed","sample_limit_reached","vfs_range_limit_reached"):
        if obs.get(field):
            flags.append(field.upper())
    tails = obs.get("unverified_tail_windows",0)
    if obs.get("discarded_trace_windows",0) > tails:
        flags.append("DISCARDED_TRACE_WINDOWS")
    if tails:
        flags.append("UNVERIFIED_TRACE_TAIL")
    return {"status":"PARTIAL", "validated":False, "validation_eligible":False,
            "flags":flags, "scheduler_reads":len(reads),
            "foreground_context_reads":len(obs.get("foreground_context_reads",[])),
            "trace_windows":len(obs.get("trace_windows",[])),
            "vfs_samples":sum(x["vfs"] is not None for x in obs.get("samples",[])),
            "tcp_samples":sum(x["tcp_delta"] is not None for x in obs.get("samples",[])),
            "reference_link_bps":obs.get("reference_link_bps",report["configuration"]["reference_link_bps"])}


def credentials(row):
    require(type(row) is dict and set(row) == {"producer_id","key_id","key_hex"}, "EVIDENCE_KEY_FORMAT")
    for key in ("producer_id","key_id"):
        require(type(row[key]) is str and LABEL.fullmatch(row[key]), "EVIDENCE_KEY_ID")
    require(type(row["key_hex"]) is str and HEX.fullmatch(row["key_hex"]), "EVIDENCE_KEY_FORMAT")
    secret = bytes.fromhex(row["key_hex"])
    require(len(set(secret)) > 1, "EVIDENCE_KEY_WEAK")
    return row["producer_id"],row["key_id"],secret


def make(report, credential):
    validate_report(report)
    producer_id,key_id,secret = credentials(credential)
    ident = report["identity"]
    # One finalized observation per producer, boot, reservation. A different
    # image, target or report for that same session is a conflict, not a new ID.
    identity = {k:ident[k] for k in ("boot","reservation")}
    identity["producer_id"] = producer_id
    eid = hashlib.sha256(ID_DOMAIN+canonical(identity)).hexdigest()
    body = {"schema":SCHEMA,"evidence_id":eid,"report_sha256":native.sha(canonical(report)),
            "provenance":{"producer_id":producer_id,"key_id":key_id,
                          "authentication":"HMAC-SHA256","trust_scope":"DIAGNOSTIC_ONLY",
                          "capture_producer":report["producer"]},
            "quality":quality(report),"report":report}
    mac = hmac.new(secret,DOMAIN+canonical(body),hashlib.sha256).hexdigest()
    raw = canonical({"body":body,"mac":mac})
    require(len(raw) <= MAX_BYTES, "EVIDENCE_ENVELOPE_SIZE")
    return eid,raw


def verify(raw, credential):
    envelope = decode(raw,MAX_BYTES)
    require(type(envelope) is dict and set(envelope) == {"body","mac"}, "EVIDENCE_ENVELOPE")
    body = envelope["body"]
    require(type(body) is dict and set(body) == {"schema","evidence_id","report_sha256",
                    "provenance","quality","report"} and body["schema"] == SCHEMA, "EVIDENCE_ENVELOPE")
    _,_,secret = credentials(credential)
    require(type(envelope["mac"]) is str and HEX.fullmatch(envelope["mac"])
            and hmac.compare_digest(envelope["mac"],hmac.new(secret,DOMAIN+canonical(body),
                                                            hashlib.sha256).hexdigest()), "EVIDENCE_MAC")
    eid, expected = make(body["report"],credential)
    require(hmac.compare_digest(raw,expected), "EVIDENCE_BODY_MISMATCH")
    return eid,body


def private_read(path, limit):
    fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= limit, "EVIDENCE_PRIVATE_FILE")
        raw = stream.read(limit+1)
        def stamp(s):return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
        require(len(raw) == info.st_size and stamp(info) == stamp(os.fstat(stream.fileno()))
                == stamp(path.lstat()), "EVIDENCE_FILE_CHANGED")
        return raw


def private_profile(profile):
    profile = Path(profile)
    info = profile.lstat()
    require(profile.is_absolute() and profile.resolve(strict=True) == profile
            and stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o022, "EVIDENCE_PROFILE")
    return profile


def load_key(profile):
    profile = private_profile(profile)
    # Provisioning document may be pretty-printed; strict duplicate rejection
    # and schema checks without requiring canonical formatting of the secret.
    raw = private_read(profile/KEY,4096)
    def unique(items):
        result = {}
        for k,v in items:
            require(k not in result,"EVIDENCE_KEY_FORMAT")
            result[k] = v
        return result
    row = json.loads(raw,object_pairs_hook=unique)
    credentials(row)
    return row


class Outbox:
    def __init__(self,profile,credential,*,min_free=MIN_FREE):
        self.profile = private_profile(profile)
        credentials(credential)
        self.credential = credential
        require(type(min_free) is int and min_free >= 0,"EVIDENCE_RESERVE")
        self.min_free = max(MIN_FREE,min_free)
        self.root = self.profile/OUTBOX
        try:
            self.root.mkdir(mode=0o700)
            _sync(self.profile)
        except FileExistsError:
            pass
        _private_dir(self.root)

    def lock(self):
        _private_dir(self.root)
        return q._lock(".lock",fcntl.LOCK_EX|fcntl.LOCK_NB,self.root)

    def inventory(self):
        ids, seen, size, pending = set(),set(),0,[]
        for i,path in enumerate(self.root.iterdir()):
            require(i < 2*MAX_REPORTS+1,"EVIDENCE_OUTBOX_LIMIT")
            if path.name == ".lock":
                continue
            match = FILE.fullmatch(path.name)
            info = path.lstat()
            require(match and stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= MAX_BYTES,
                    "EVIDENCE_OUTBOX_ENTRY")
            ids.add(match[2])
            inode = (info.st_dev,info.st_ino)
            if inode not in seen:
                size += info.st_size
                seen.add(inode)
            if match[1] == ".pending-":
                pending.append(path)
        require(len(ids) <= MAX_REPORTS and size <= MAX_TOTAL,"EVIDENCE_OUTBOX_LIMIT")
        return ids,size,pending

    def publish(self,pending,eid,raw):
        require(hmac.compare_digest(private_read(pending,MAX_BYTES),raw),"EVIDENCE_PENDING_CONFLICT")
        final = self.root/("evidence-"+eid+".json")
        try:
            os.link(pending,final,follow_symlinks=False)
        except FileExistsError:
            require(hmac.compare_digest(private_read(final,MAX_BYTES),raw),"EVIDENCE_SESSION_CONFLICT")
        # A committed final entry is durable before deleting recovery staging.
        _sync(self.root)
        pending.unlink()
        _sync(self.root)

    def put(self,report):
        eid,raw = make(report,self.credential)
        with self.lock():
            ids,size,_ = self.inventory()
            final = self.root/("evidence-"+eid+".json")
            pending = self.root/(".pending-"+eid+".json")
            if os.path.lexists(final):
                require(hmac.compare_digest(private_read(final,MAX_BYTES),raw),"EVIDENCE_SESSION_CONFLICT")
                if os.path.lexists(pending):
                    require(hmac.compare_digest(private_read(pending,MAX_BYTES),raw),"EVIDENCE_PENDING_CONFLICT")
                    self.publish(pending,eid,raw)
                else:
                    _sync(self.root)
                return eid,"EXISTS"
            if os.path.lexists(pending):
                previous = private_read(pending,MAX_BYTES)
                require(raw.startswith(previous),"EVIDENCE_PENDING_CONFLICT")
                if previous == raw:
                    # An interrupted write may have reached disk but not fsync.
                    fd = os.open(pending,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    try:os.fsync(fd)
                    finally:os.close(fd)
                    _sync(self.root)
                    self.publish(pending,eid,raw)
                    return eid,"RECOVERED"
                # Only a byte-for-byte prefix of the same authenticated
                # regenerated envelope can be replaced; never destroy unknown.
                pending.unlink()
                _sync(self.root)
                size -= len(previous)
            require((eid in ids or len(ids) < MAX_REPORTS) and size+len(raw) <= MAX_TOTAL
                    and shutil.disk_usage(self.root).free >= self.min_free+len(raw),"EVIDENCE_OUTBOX_FULL")
            _write_new(pending,raw)
            _sync(self.root)
            self.publish(pending,eid,raw)
            return eid,"EXPORTED"

    def recover(self):
        recovered,blocked = 0,0
        with self.lock():
            _,_,pending = self.inventory()
            for path in sorted(pending):
                try:
                    raw = private_read(path,MAX_BYTES)
                    eid,_ = verify(raw,self.credential)
                    require(path.name == ".pending-"+eid+".json","EVIDENCE_PENDING_ID")
                    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    try:os.fsync(fd)
                    finally:os.close(fd)
                    _sync(self.root)
                    self.publish(path,eid,raw)
                    recovered += 1
                except Exception:
                    blocked += 1
        return {"recovered":recovered,"blocked":blocked}


def opt_in(root,state):
    _private_dir(root)
    row = q.read_state(root,ENABLE)
    if row is None:
        return None
    require(set(row) == {"boot","descriptor_sha256","key_id"}
            and row["boot"] == state["boot"]
            and row["descriptor_sha256"] == state["squashfs_digest"]
            and type(row["key_id"]) is str and LABEL.fullmatch(row["key_id"]),
            "EVIDENCE_EXPORT_PIN")
    return row


def export_if_enabled(owner,state,report):
    """Run only after B's finalization; never interfere with game/cleanup."""
    try:
        row = opt_in(owner.root,state)
        if row is None:
            return "DISABLED"
        identity = report["identity"]
        require(all(identity[k] == state[s] for k,s in
                    (("boot","boot"),("reservation","reservation"),
                     ("descriptor_sha256","squashfs_digest"),("generation","generation"),
                     ("game_id","game"))), "EVIDENCE_EXPORT_IDENTITY")
        require(identity["manifest_digest"] == state["native"]["manifest_digest"],
                "EVIDENCE_EXPORT_IDENTITY")
        key = load_key(owner.profile)
        require(key["key_id"] == row["key_id"],"EVIDENCE_EXPORT_KEY_PIN")
        reserve = getattr(owner,"limits",{}).get("reserve_bytes",MIN_FREE)
        outbox = Outbox(owner.profile,key,min_free=reserve)
        recovery = outbox.recover()
        eid,result = outbox.put(report)
        try:
            q.write_state(owner.root,STATUS,{"reservation":state["reservation"],"result":result,
                          "evidence_id":eid,"recovery":recovery})
        except Exception:
            pass  # the durable record remains authoritative
        return result
    except Exception:
        try:
            _private_dir(owner.root)
            q.write_state(owner.root,STATUS,{"reservation":state["reservation"],"result":"BLOCKED"})
        except Exception:
            pass
        return "BLOCKED"


def retry_latest(owner, boot, reservation):
    """Explicit local recovery of the current private snapshot only."""
    _private_dir(owner.root)
    row = q.read_state(owner.root,ENABLE)
    require(row is not None and row.get("boot") == boot,"EVIDENCE_EXPORT_PIN")
    report = decode(private_read(owner.root/evidence.REPORT,evidence.MAX_BYTES),evidence.MAX_BYTES)
    validate_report(report)
    ident = report["identity"]
    require(ident["boot"] == boot and ident["reservation"] == reservation
            and ident["descriptor_sha256"] == row.get("descriptor_sha256"),"EVIDENCE_EXPORT_IDENTITY")
    # Same boot and still-authorized descriptor/generation/native manifest.
    pilot=q.read_state(owner.root,"native-squashfs-pilot-v1")
    platform.authorization_target(pilot,boot=True,expected=ident["target"])
    require(all(pilot[k]==ident[k] for k in ("boot", *platform.PIN_FIELDS)),
            "EVIDENCE_EXPORT_PILOT")
    state = {"boot":boot,"reservation":reservation,"generation":ident["generation"],
             "squashfs_digest":ident["descriptor_sha256"],"game":ident["game_id"],
             "native":{"manifest_digest":ident["manifest_digest"]}}
    return export_if_enabled(owner,state,report)
