"""One-shot E5 transport check. Never enters real outbox or instrumentation."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as d

RECEIVER="ubuntu-e5-synthetic"
COMMAND="masqelec-evidence-synthetic-v1"
PROFILE=Path("/storage/.kodi/userdata/addon_data/service.cloud.masqelec")


def run(folder, stage, host, source, interface, credential):
    d.private_dir(folder)
    ex.require(folder.name=="runtime-evidence-e5-synthetic-v1","E5_SENDER_LOCATION")
    # The only transfer is an already prepared, authenticated synthetic envelope.
    raw=ex.private_read(folder/"envelope.json",ex.MAX_BYTES)
    eid,body=ex.verify(raw,credential)
    ident=body["report"]["identity"]
    ex.require(ident["port_id"]=="synthetic" and ident["boot"]=="synthetic-e5"
               and ident["reservation"].startswith("e5-"),"E5_SENDER_IDENTITY")
    def lan():
        import ipaddress
        for ip in (host,source):
            ex.require(any(ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(n) for n in
                       ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")),"E5_SENDER_IP")
        row=subprocess.check_output(["ip","-4","route","get",host],timeout=3).decode().split()
        ex.require("via" not in row and row[row.index("dev")+1]==interface
                   and row[row.index("src")+1]==source and (Path("/sys/class/net")/interface/"device").exists(),
                   "E5_SENDER_ROUTE")
        return True
    lan()
    row={"host":host,"port":22,"user":"ubuntu","identity_file":str(folder/"id_ed25519"),
         "known_hosts":str(folder/"known_hosts"),"receiver_id":RECEIVER}
    for path in (folder/"id_ed25519",folder/"known_hosts"):
        ex.private_read(path,8192)
    args=d.ssh_args(row)
    args[1:1]=["-b",source]
    args[-1]=COMMAND
    def send(payload):
        return d.exchange(args,payload,allowed=lan)
    first=folder/"first-ack.json"
    if stage=="first":
        ex.require(not os.path.lexists(first),"E5_FIRST_EXISTS")
        ack=send(raw)
        d.verify_receipt(ack,raw,credential,RECEIVER)
        ex._write_new(first,ack)
        ex._sync(folder)
        return {"stage":"first","evidence_id":eid,"authenticated_ssh":True,"hmac_ack":True}
    previous=ex.private_read(first,d.MAX_ACK)
    d.verify_receipt(previous,raw,credential,RECEIVER)
    ack=send(raw)
    d.verify_receipt(ack,raw,credential,RECEIVER)
    ex.require(ack==previous,"E5_ACK_CHANGED")
    receipts=folder/"acks"
    receipts.mkdir(mode=0o700,exist_ok=True)
    d.private_dir(receipts)
    d.commit_receipt(receipts,receipts/("receipt-"+eid+".json"),ack)
    invalid=ex.decode(raw,ex.MAX_BYTES)
    mac=invalid["mac"]
    invalid["mac"]=("1" if mac[0]=="0" else "0")+mac[1:]
    try:
        send(ex.canonical(invalid))
    except ValueError as exc:
        # Only a remote nonzero exit is evidence of rejection; timeout is not.
        ex.require(str(exc)=="DELIVERY_SSH_FAILED","E5_INVALID_TEST_INCONCLUSIVE")
    else:
        raise ValueError("E5_INVALID_ACCEPTED")
    ex.require(send(raw)==previous,"E5_POST_REJECT_ACK")
    return {"stage":"retry","evidence_id":eid,"identical_ack":True,"persistent_ack":True,
            "invalid_hmac_rejected":True,"post_rejection_valid_ack":True}


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=("first","retry"))
    p.add_argument("--host",required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--interface",required=True)
    a=p.parse_args()
    try:
        ex.require(os.geteuid()==0,"E5_ROOT")
        folder=PROFILE/"runtime-evidence-e5-synthetic-v1"
        result=run(folder,a.stage,a.host,a.source,a.interface,ex.load_key(PROFILE))
        print(ex.canonical(result).decode().strip())
        return 0
    except Exception:
        print("E5_SENDER_BLOCKED",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
