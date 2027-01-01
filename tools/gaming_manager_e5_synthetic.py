"""E5: single-envelope synthetic SSH receiver, outside calibration state."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import uuid

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as delivery
import gaming_manager_evidence_receive as recv
import gaming_manager_port_evidence as pe
import gaming_manager_lan as lan

RECEIVER = "ubuntu-e5-synthetic"
COMMAND = "masqelec-evidence-synthetic-v1"
SOURCE = Path(__file__).resolve().parents[1]
FIXTURE = SOURCE/"tests/fixtures/gaming_runtime_evidence_export_v1.json"


def locations():
    home = Path.home()
    state = home/".local/state/masqelec/gaming-manager"
    root = state.parent/"gaming-manager-e5-synthetic-v1"
    return state, root, lan.lab_dir()


def doc(path, limit=1024**2):
    return ex.decode(ex.private_read(path, limit), limit)


def write(path, value):
    lan.write_new(path, ex.canonical(value))


def snapshot(state):
    folder = pe.private_dir(state/"port-profile-lab-v1")
    rows = {}
    for p in sorted(folder.iterdir()):
        pe.check_file(p)
        with p.open("rb") as f:
            before = os.fstat(f.fileno())
            digest = hashlib.file_digest(f, "sha256").hexdigest()
            after = os.fstat(f.fileno())
        stamp = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        ex.require(stamp(before)==stamp(after)==stamp(p.lstat()), "E5_REAL_CHANGED")
        rows[p.name] = {"sha256":digest,"stamp":list(stamp(after))}
    return rows


def trust(lab):
    keys = pe.credentials_map(doc(lab/"credentials.json"))
    key = (lan.PRODUCER, lan.KEY_ID)
    ex.require(set(keys)=={key}, "E5_CREDENTIAL")
    return keys, keys[key]


def prepare(state, root, lab, public):
    pe.private_dir(state); pe.private_dir(lab)
    ex.require(root==state.parent/"gaming-manager-e5-synthetic-v1" and root.parent.resolve()==root.parent,
               "E5_STATE")
    row=lan.load(state)
    source,dev=lan.route(row["host"])
    key=lan.pubkey(public)
    real=(lab/"receiver-authorized-key").read_text().split("ssh-ed25519 ")[1].split()[0]
    ex.require(key.split()[1]!=real and key!=lan.pubkey(lab/"probe-key.pub"), "E5_SSH_KEY_REUSE")
    keys,cred=trust(lab)
    report=ex.decode(FIXTURE.read_bytes(),ex.MAX_BYTES)["body"]["report"]
    report["identity"]["reservation"]="e5-"+uuid.uuid4().hex
    report["identity"]["boot"]="synthetic-e5"
    pin={"producer_id":lan.PRODUCER,"identity":pe.binding(report)}
    real_pins=doc(lab/"pins.json")
    ex.require(all(p["identity"]["game_id"]!=pin["identity"]["game_id"] for p in real_pins),
               "E5_REAL_IDENTITY")
    eid,raw=ex.make(report,cred)
    baseline=snapshot(state)
    for p in (root,SOURCE):
        ex.require(re.fullmatch(r"/[A-Za-z0-9_./-]+",str(p)), "E5_PATH")
    root.mkdir(mode=0o700)
    for name in ("port-profile-lab-v1","acks"):
        (root/name).mkdir(mode=0o700)
    write(root/"real-before.json",baseline)
    write(root/"pins.json",[pin])
    lan.write_new(root/"envelope.json",raw)
    write(root/"binding.json",{"master":row,"local":source,"interface":dev,"evidence_id":eid,
                              "sha256":hashlib.sha256(raw).hexdigest()})
    command=f"/usr/bin/env PYTHONPATH={SOURCE}/tools:{SOURCE}/service.cloud.masqelec /usr/bin/python3 {SOURCE}/tools/gaming_manager_e5_synthetic.py receive"
    line=f'restrict,from="{row["host"]}",command="{command}" {key} masqelec-e5-synthetic\n'
    lan.write_new(root/"receiver-authorized-key",line.encode())
    return {"scope":"synthetic-only","receiver_id":RECEIVER,"command":COMMAND,"evidence_id":eid,
            "state":str(root),"real_ledger_preserved":True}


def same_real(state,root):
    ex.require(snapshot(state)==doc(root/"real-before.json"),"E5_REAL_CHANGED")


def guarded_receive(state,root,lab,raw):
    pe.private_dir(root); pe.private_dir(lab)
    same_real(state,root)
    cfg=doc(root/"binding.json")
    peer, _, local, _=os.environ.get("SSH_CONNECTION","").split()
    row=lan.load(state)
    ex.require(os.environ.get("SSH_ORIGINAL_COMMAND")==COMMAND and row==cfg["master"]
               and peer==row["host"] and local==cfg["local"]
               and lan.route(peer)==(local,cfg["interface"]), "E5_SSH_PEER")
    keys,cred=trust(lab)
    pins=doc(root/"pins.json")
    eid,_=pe.authenticate(raw,keys,pins)
    ex.require(eid==cfg["evidence_id"] and hashlib.sha256(raw).hexdigest()==cfg["sha256"],
               "E5_ENVELOPE_PIN")
    store=pe.private_dir(root/"port-profile-lab-v1")
    ackdir=pe.private_dir(root/"acks")
    fd=os.open(root/"receive.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        ack=recv.receive(raw,store,keys,pins,RECEIVER)
        delivery.verify_receipt(ack,raw,cred,RECEIVER)
        delivery.commit_receipt(ackdir,ackdir/("receipt-"+eid+".json"),ack)
        same_real(state,root)
        return ack
    finally:
        os.close(fd)


def inspect(state,root,lab,phase):
    same_real(state,root)
    cfg=doc(root/"binding.json")
    raw=ex.private_read(root/"envelope.json",ex.MAX_BYTES)
    keys,cred=trust(lab)
    eid=cfg["evidence_id"]
    pe.authenticate(raw,keys,doc(root/"pins.json"))
    dbpath=pe.private_dir(root/"port-profile-lab-v1")/pe.DB
    pe.check_file(dbpath)
    db=sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)
    try:
        ex.require(db.execute("PRAGMA quick_check").fetchone()==("ok",),"E5_SQLITE")
        rows=db.execute("SELECT id,raw FROM evidence").fetchall()
        receipts=db.execute("SELECT id,received_at FROM delivery_receipts").fetchall()
    finally: db.close()
    ex.require(rows==[(eid,raw)] and len(receipts)==1 and receipts[0][0]==eid,"E5_DEDUP")
    ack=ex.private_read(root/"acks"/("receipt-"+eid+".json"),delivery.MAX_ACK)
    delivery.verify_receipt(ack,raw,cred,RECEIVER)
    observed={"evidence_id":eid,"received_at":receipts[0][1],"ack_sha256":hashlib.sha256(ack).hexdigest()}
    if phase=="first":
        write(root/"first.json",observed)
    else:
        ex.require(observed==doc(root/"first.json"),"E5_FIRST_RECEIPT_CHANGED")
    same_real(state,root)
    return dict(observed,records=1,real_ledger_unchanged=True,phase=phase)


def authorize(root):
    line=ex.private_read(root/"receiver-authorized-key",8192).decode().strip()
    blob=line.split("ssh-ed25519 ")[1].split()[0]
    ssh=Path.home()/".ssh"
    ex.require(ssh.resolve()==ssh and ssh.is_dir() and ssh.stat().st_uid==os.geteuid()
               and not ssh.stat().st_mode & 0o022,"E5_SSH_DIR")
    path=ssh/"authorized_keys"
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+b") as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        pe.check_file(path)
        old=f.read()
        other=ssh/"authorized_keys2"
        if os.path.lexists(other):
            ex.require(blob not in ex.private_read(other,1024**2).decode().split(),"E5_EXISTING_KEY")
        matches=[r for r in old.decode().splitlines() if blob in r.split()]
        ex.require(not matches or matches==[line],"E5_EXISTING_KEY")
        if not matches:
            lan.write_new(root/"authorized_keys.before",old)
            f.seek(0,2)
            f.write((("\n" if old and not old.endswith(b"\n") else "")+line+"\n").encode())
            f.flush(); os.fsync(f.fileno())
    return {"synthetic_receiver":"AUTHORIZED"}


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("prepare","authorize","receive","first","final"))
    p.add_argument("--public",type=Path)
    a=p.parse_args()
    state,root,lab=locations()
    try:
        if a.action=="receive":
            raw=sys.stdin.buffer.read(ex.MAX_BYTES+1)
            ex.require(0<len(raw)<=ex.MAX_BYTES,"E5_SIZE")
            sys.stdout.buffer.write(guarded_receive(state,root,lab,raw))
            return 0
        if a.action=="prepare": result=prepare(state,root,lab,a.public)
        elif a.action=="authorize": result=authorize(pe.private_dir(root))
        else: result=inspect(state,root,lab,a.action)
        print(ex.canonical(result).decode().strip())
        return 0
    except Exception:
        print("E5_BLOCKED",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
