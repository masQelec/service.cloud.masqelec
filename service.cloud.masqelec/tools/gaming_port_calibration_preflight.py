"""Read-only E6 capability audit. Never creates a marker or starts a session."""
import argparse
import os
from pathlib import Path
import shutil
import hashlib
import re
import subprocess
from lib import gaming_port_calibration as c
from lib import gaming_port_calibration_delivery as delivery
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence as ev
from lib import gaming_runtime_observations as obs
from lib import quiesce as q

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--profile",required=True,type=Path)
    p.add_argument("--host",required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--interface",required=True)
    a=p.parse_args()
    checks={}
    def test(name,fn):
        try: checks[name]="PASS" if fn() else "HOLD"
        except Exception: checks[name]="HOLD"
    test("ROOT",lambda:os.geteuid()==0)
    def role():
        from lib import gaming_editorial,gaming_native_fuse
        return gaming_editorial.role()=="MASTER" and gaming_native_fuse.target()=="NG"
    test("MASTER_NG",role)
    test("PRIVATE_PROFILE",lambda:bool(ex.private_profile(a.profile)))
    test("HMAC_EXISTING",lambda:ex.credentials(ex.load_key(a.profile))[2]!=bytes(range(32)))
    test("LAN_DIRECT",lambda:delivery.route(a.host,a.source,a.interface))
    test("CAPTURE_MARKERS_ABSENT",lambda:not any(os.path.lexists(q.ROOT/n) for n in (ev.ENABLE,obs.ENABLE,ex.ENABLE,c.ENABLE)))
    test("SENDER_GATE_ABSENT",lambda:not os.path.lexists(a.profile/delivery.GATE))
    test("STORAGE_RESERVE",lambda:shutil.disk_usage(a.profile).free>=ex.MIN_FREE+128*1024**2)
    test("TRACEFS_READABLE",lambda:any((r/"events/block/block_bio_queue/format").is_file() and (r/"instances").is_dir() for r in (Path("/sys/kernel/tracing"),Path("/sys/kernel/debug/tracing"))))
    test("CPU_READABLE",lambda:c._cpu() is not None)
    test("INTERFACE_READABLE",lambda:c._interface(a.interface) is not None)
    for k,v in checks.items():print(k+"="+v)
    # Private paths, URLs and command lines are never printed. This is a
    # read-only before/after fingerprint, not proof of uninterrupted playback.
    try:
        lines=Path("/proc/self/mountinfo").read_bytes().splitlines()
        media=sorted(x for x in lines if b" - fuse.rclone " in x)
        print("RCLONE_MOUNT_COUNT="+str(len(media)))
        print("RCLONE_MOUNT_SHA256="+hashlib.sha256(b"\n".join(media)).hexdigest())
    except OSError: print("RCLONE_MOUNT_SNAPSHOT=UNKNOWN")
    try:
        raw=subprocess.check_output(["systemctl","list-units","--type=service","--all","--plain","--no-legend","--no-pager"],timeout=5).decode()
        names=sorted({line.split()[0] for line in raw.splitlines() if line.split() and
            re.fullmatch(r"(?:rclone[-_][A-Za-z0-9_.@-]+|[A-Za-z0-9_.@-]*tvheadend[A-Za-z0-9_.@-]*)[.]service",line.split()[0])})
        for name in names:
            status=subprocess.check_output(["systemctl","show",name,"-p","MainPID","-p","NRestarts","-p","ActiveState","--no-pager"],timeout=3).decode()
            safe=[line for line in status.splitlines() if re.fullmatch(r"(?:MainPID|NRestarts)=[0-9]+|ActiveState=[a-z]+",line)]
            print("SERVICE="+name+" "+" ".join(safe))
        if not names: print("PROTECTED_SERVICE_SNAPSHOT=UNKNOWN")
    except (OSError,ValueError,subprocess.SubprocessError): print("PROTECTED_SERVICE_SNAPSHOT=UNKNOWN")
    print("READ_ONLY_CAPABILITY_AUDIT="+("PASS" if all(v=="PASS" for v in checks.values()) else "HOLD"))
    from lib import gaming_port_calibration_capture as capture
    readings=capture.health()
    for name,value in readings.items():
        print(name.upper()+"="+(str(value) if value is not None else "UNKNOWN"))
    print("CAPTURE_RESOURCE_SAFETY="+(capture.abort_reason(readings) or "NO_THRESHOLD_OBSERVED"))
    for event in ("syscalls/sys_enter_read","syscalls/sys_enter_pread64",
                  "filemap/mm_filemap_add_to_page_cache","fuse/fuse_request_send"):
        present=any((r/"events"/event/"format").is_file() for r in
                    (Path("/sys/kernel/tracing"),Path("/sys/kernel/debug/tracing")))
        print("TRACEPOINT_"+event.replace("/","_").upper()+"="+("PRESENT" if present else "UNKNOWN"))
    print("RAW_CAPTURE_LOCAL=PREPARED")
    print("LOGICAL_READS_COMPLETE=UNKNOWN")
    print("RCLONE_PAYLOAD_ATTRIBUTION=UNKNOWN")
    print("CACHE_HIT_MISS_EXACT=UNKNOWN")
    print("RAW_CAPTURE_TRANSFER=HOLD")
    print("PHYSICAL_VALIDATION=HOLD")
    print("REAL_TRANSPORT=HOLD")
    return 0 if all(v=="PASS" for v in checks.values()) else 1
if __name__=="__main__": raise SystemExit(main())
