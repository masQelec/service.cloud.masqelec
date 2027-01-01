"""One-shot E6 delivery; no integration with automatic delivery/timers."""
import fcntl
import ipaddress
import os
from pathlib import Path
import re
import subprocess
from . import gaming_runtime_evidence_export as ex
from . import gaming_runtime_evidence_delivery as d
from . import gaming_port_calibration as c
from . import gaming_port_calibration_wire as w
from . import quiesce as q

COMMAND="masqelec-port-calibration-receive-v1"
GATE="runtime-calibration-send-authorize-v1.json"
RECEIPTS="runtime-calibration-receipts-v1"

def route(host,source,interface):
    for ip in (host,source):
        parsed=ipaddress.IPv4Address(ip)
        w.need(str(parsed)==ip and any(parsed in ipaddress.IPv4Network(n) for n in
               ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")),"LAN_IP")
    w.need(host!=source and re.fullmatch(r"[A-Za-z0-9_.-]{1,15}",interface)
           and (Path("/sys/class/net")/interface/"device").exists(),"LAN_INTERFACE")
    row=subprocess.check_output(["ip","-4","route","get",host],timeout=3).decode().split()
    w.need("via" not in row and row[row.index("dev")+1]==interface and
           row[row.index("src")+1]==source,"LAN_ROUTE")
    return True

def preflight(profile):
    profile=ex.private_profile(profile)
    row=ex.decode(ex.private_read(profile/GATE,8192),8192)
    w.obj(row,"boot parent_evidence_id extension_sha256 host source interface receiver_id user port identity_file known_hosts")
    w.digest(row["parent_evidence_id"]); w.digest(row["extension_sha256"]); w.label(row["receiver_id"])
    w.need(row["boot"]==Path("/proc/sys/kernel/random/boot_id").read_text().strip(),"BOOT")
    w.need(row["user"]=="ubuntu" and type(row["port"]) is int and 1<=row["port"]<=65535,"SSH_CONFIG")
    for field in ("identity_file","known_hosts"):
        p=Path(row[field])
        w.need(p.is_absolute() and p.resolve(strict=True)==p,"SSH_PATH")
        w.need(not p.is_relative_to(profile/ex.OUTBOX) and not p.is_relative_to(profile/c.OUTBOX),"SSH_PATH")
        ex.private_read(p,8192)
    w.need(row["identity_file"]!=row["known_hosts"],"SSH_PATH")
    eid=row["parent_evidence_id"]
    key=ex.load_key(profile)
    w.need(ex.credentials(key)[2]!=bytes(range(32)),"FIXTURE_KEY_FORBIDDEN")
    parent=ex.private_read(profile/ex.OUTBOX/("evidence-"+eid+".json"),ex.MAX_BYTES)
    raw=ex.private_read(profile/c.OUTBOX/("calibration-"+eid+".json"),w.MAX_BYTES)
    _,body=c.verify(raw,parent,key)
    _,parent_body=ex.verify(parent,key)
    w.need(parent_body["report"]["identity"]["boot"]==row["boot"],"PARENT_BOOT")
    w.need(body["identity"]["parent_evidence_id"]==eid and w.sha(raw)==row["extension_sha256"],"SEND_PIN")
    ack=ex.private_read(profile/d.DIRECTORY/("receipt-"+eid+".json"),d.MAX_ACK)
    d.verify_receipt(ack,parent,key,row["receiver_id"])
    route(row["host"],row["source"],row["interface"])
    return row,key,parent,raw

def deliver(profile, *, exchange=d.exchange):
    row,key,parent,raw=preflight(profile)
    eid,_=c.verify(raw,parent,key)
    root=Path(profile)/RECEIPTS
    try: root.mkdir(mode=0o700); ex._sync(root.parent)
    except FileExistsError: pass
    d.private_dir(root)
    with q._lock(".delivery-lock",fcntl.LOCK_EX|fcntl.LOCK_NB,root):
        dest=root/("receipt-"+eid+".json")
        entries=list(root.iterdir())
        w.need(len(entries)<=2*c.LIMIT+1 and all(p.name==".delivery-lock" or
            re.fullmatch(r"(?:[.]pending-)?receipt-[a-f0-9]{64}[.]json",p.name) for p in entries),"RECEIPT_QUOTA")
        count=len({p.name.removeprefix(".pending-") for p in entries if p.name!=".delivery-lock"})
        w.need(count<c.LIMIT or any(p.name in (dest.name,".pending-"+dest.name) for p in entries),"RECEIPT_QUOTA")
        if os.path.lexists(dest):
            c.verify_receipt(ex.private_read(dest,d.MAX_ACK),raw,parent,key,row["receiver_id"])
            return "EXISTS"
        args=d.ssh_args(row); args[1:1]=["-b",row["source"]]; args[-1]=COMMAND
        def allowed():
            current=ex.decode(ex.private_read(Path(profile)/GATE,8192),8192)
            return current==row and route(row["host"],row["source"],row["interface"])
        ack=exchange(args,raw,allowed=allowed)
        c.verify_receipt(ack,raw,parent,key,row["receiver_id"])
        d.commit_receipt(root,dest,ack)
        return "DELIVERED"
