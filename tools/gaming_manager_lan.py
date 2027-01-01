"""E2: explicit LAN-only laboratory transport, separate from production trust."""
import argparse
import getpass
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import tempfile

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as delivery
import gaming_manager_port_evidence as pe

NAME = "master-lan-v1.json"
LAB = "gaming-manager-evidence-lab-v1"
DEFAULT = {"host": "192.168.1.102", "port": 22, "user": "root"}
RECEIVER = "ubuntu-lab"
PRODUCER = "master-ng-lab"
KEY_ID = "e2-lab-v1"
PROBE = "masqelec-evidence-probe-v1"


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    ex.require(str(ip) == value and any(ip in ipaddress.IPv4Network(n) for n in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")), "LAN_PRIVATE_IPV4")
    return str(ip)


def validate(row):
    ex.require(type(row) is dict and set(row) == set(DEFAULT), "LAN_CONFIG")
    lan_ip(row["host"])
    ex.require(type(row["port"]) is int and 1 <= row["port"] <= 65535
               and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", row["user"]) is not None, "LAN_CONFIG")
    return dict(row)


def load(state):
    path = pe.private_dir(state) / NAME
    if not os.path.lexists(path):
        return dict(DEFAULT)
    return validate(ex.decode(ex.private_read(path, 4096), 4096))


def save(state, row):
    row = validate(row)
    state = pe.private_dir(state)
    path = state / NAME
    if os.path.lexists(path):
        ex.private_read(path, 4096)
    fd, temp = tempfile.mkstemp(prefix=".master-lan-", dir=state)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(ex.canonical(row)); stream.flush(); os.fsync(stream.fileno())
        os.replace(temp, path)
        ex._sync(state)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)
    return row


def route(host):
    host = lan_ip(host)
    rows = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "get", host], timeout=3))
    ex.require(len(rows) == 1, "LAN_ROUTE")
    row = rows[0]
    dev = row.get("dev", "")
    ex.require(re.fullmatch(r"[a-zA-Z0-9_.-]+", dev) and "gateway" not in row
               and row.get("type", "unicast") == "unicast"
               and (Path("/sys/class/net") / dev / "device").exists(), "LAN_DIRECT_PHYSICAL_ROUTE")
    src = lan_ip(row["prefsrc"])
    ex.require(src != host, "LAN_PEER")
    return src, dev


def lab_dir():
    return Path.home() / ".config" / "masqelec" / LAB


def probe(state, folder=None):
    row = load(state)
    source, dev = route(row["host"])
    result = {"source": source, "interface": dev, "tcp": "HOLD", "authentication": "HOLD"}
    try:
        with socket.create_connection((row["host"], row["port"]), timeout=3, source_address=(source, 0)):
            result["tcp"] = "PASS"
    except OSError:
        return result
    folder = folder or lab_dir()
    try:
        pe.private_dir(folder)
        for name in ("probe-key", "master-known-hosts"):
            ex.private_read(folder / name, 8192)
        ex.require(route(row["host"]) == (source, dev), "LAN_ROUTE_CHANGED")
        args = delivery.ssh_args(dict(row, identity_file=str(folder/"probe-key"),
                                     known_hosts=str(folder/"master-known-hosts")))
        args[1:1] = ["-b", source]
        args[-1] = PROBE
        call = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
        result["authentication"] = "PASS" if (call.returncode == 0 and call.stdout == b""
                                           and route(row["host"]) == (source, dev)) else "HOLD"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


def last_received(state):
    path = state / "port-profile-lab-v1" / pe.DB
    if not os.path.lexists(path):
        return None
    pe.private_dir(path.parent)
    pe.check_file(path)
    db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=2)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_receipts'").fetchone():
            return None
        row = db.execute("SELECT r.id,r.received_at FROM delivery_receipts r JOIN evidence e ON e.id=r.id ORDER BY r.rowid DESC LIMIT 1").fetchone()
        return dict(zip(("id", "received_at"), row)) if row else None
    finally:
        db.close()


def write_new(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data); stream.flush(); os.fsync(stream.fileno())
    ex._sync(path.parent)


def pubkey(path):
    raw = Path(path).read_text().split()
    ex.require(len(raw) >= 2 and raw[0] == "ssh-ed25519" and re.fullmatch(r"[A-Za-z0-9+/=]+", raw[1]), "LAN_PUBLIC_KEY")
    import base64
    import struct
    blob = base64.b64decode(raw[1], validate=True)
    ex.require(blob[:19] == struct.pack(">I", 11)+b"ssh-ed25519"+struct.pack(">I", 32)
               and len(blob) == 51, "LAN_PUBLIC_KEY")
    return " ".join(raw[:2])


def prepare(state, config, delivery_pub, master_host_pub, source):
    """Only after Galaxy integrity PASS, use existing signed objects to derive pins."""
    import gaming_manager_port_tasks as tasks
    import gaming_manager_port_release as release
    req = tasks.pinned_request("port-galaxy-check", config)
    result = tasks.galaxy(req)
    ex.require(result["status"] == "LOCAL_INTEGRITY_PASS", "GALAXY_INTEGRITY")
    port, descriptor, ctx = tasks.base_inputs(req)
    ex.require(ctx["descriptor_sha256"] == "f594cb379663328521a98707d0d89b2822e8c03ad3219dd3db1d3a0d6f91b517"
               and ctx["manifest_digest"] == "234f2e3b1d5be009db88a303a92fca131e993e6ec7a6a4251722fa7f6831a4ff"
               and ctx["catalog_parent"] == "2ffc6bdac44635ff136fa0f0cb7115329371d84c"
               and result["integrity"]["tree_sha256"] == "f078c07e8d6250539f554851b8dc6dd502bd1391a0aa38fceb6bd442ae61a4c1"
               and result["integrity"]["root_hash"] == "5e0289d39aad075f30270cb4e23291946f76cdd299c7d79c1ecf5c5ed247ce10", "GALAXY_CLOUD_PINS")
    identity = release.identities(port, descriptor, ctx)["Amlogic-ng.arm"]
    ex.require(identity["profile_revision"] == 1, "GALAXY_PROFILE")
    row = load(state)
    ubuntu, dev = route(row["host"])
    delivery_key, host_key = pubkey(delivery_pub), pubkey(master_host_pub)
    ex.require(delivery_key != host_key, "LAN_KEY_REUSE")
    source = Path(source).resolve(strict=True)
    ex.require(source == Path(__file__).resolve().parents[1], "LAN_SOURCE")
    folder = lab_dir()
    store = state/"port-profile-lab-v1"
    if not os.path.lexists(store):
        store.mkdir(mode=0o700)
    pe.private_dir(store)
    for p in (state, folder, source, store):
        ex.require(re.fullmatch(r"/[A-Za-z0-9_./-]+", str(p)), "LAN_PATH")
    # New lab trust only; no overwrite, no rotation.
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.mkdir(mode=0o700)
    credential = {"producer_id": PRODUCER, "key_id": KEY_ID, "key_hex": secrets.token_hex(32)}
    write_new(folder/"credentials.json", ex.canonical([credential]))
    write_new(folder/"master-key.json", ex.canonical(credential))
    write_new(folder/"pins.json", ex.canonical([{"producer_id": PRODUCER, "identity": identity}]))
    (folder/"inbox").mkdir(mode=0o700)
    write_new(folder/"cycle-config.json", ex.canonical({k:config[k] for k in ("dist","public_key","context","descriptor")} |
        {"inbox":str(folder/"inbox"),"credentials":str(folder/"credentials.json"),"pins":str(folder/"pins.json")}))
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "masqelec-e2-probe",
                    "-f", str(folder/"probe-key")], check=True, timeout=15)
    host = row["host"] if row["port"] == 22 else f'[{row["host"]}]:{row["port"]}'
    write_new(folder/"master-known-hosts", (host+" "+host_key+"\n").encode())
    command = (f"/usr/bin/env PYTHONPATH={source}/tools:{source}/service.cloud.masqelec "
               f"/usr/bin/python3 {source}/tools/gaming_manager_lan.py receive --state {state}")
    line = f'restrict,from="{row["host"]}",command="{command}" {delivery_key} masqelec-e2-delivery\n'
    write_new(folder/"receiver-authorized-key", line.encode())
    write_new(folder/"master-probe-authorized-key",
              (f'restrict,from="{ubuntu}",command="/bin/true" '+pubkey(folder/"probe-key.pub")+" masqelec-e2-probe\n").encode())
    save(state, row)
    return {"galaxy":result["integrity"],"ubuntu_lan_ip":ubuntu,"interface":dev,
            "receiver_id":RECEIVER,"receiver_user":getpass.getuser(),"producer_id":PRODUCER,
            "key_id":KEY_ID,"master":row,"folder":str(folder),"receiver_enabled":False}


def receive(state):
    row = load(state)
    peer, _, local, _ = os.environ.get("SSH_CONNECTION", "").split()
    source, _ = route(row["host"])
    ex.require(peer == row["host"] and local == source, "LAN_SSH_PEER")
    folder = pe.private_dir(lab_dir())
    import gaming_manager_evidence_receive as receiver
    import sys
    sys.argv = [sys.argv[0], "--store", str(state/"port-profile-lab-v1"),
                "--credentials", str(folder/"credentials.json"), "--pins", str(folder/"pins.json"),
                "--receiver-id", RECEIVER]
    if os.environ.get("SSH_ORIGINAL_COMMAND")==receiver.CALIBRATION_COMMAND:
        # Separate, default-off receiver capability. Existing forced SSH key
        # and peer pin remain authoritative. No synthetic receiver reuse.
        gate=ex.decode(ex.private_read(folder/"calibration-receiver-enable-v1.json",4096),4096)
        ex.require(gate=={"receiver_id":RECEIVER,"host":row["host"],"source":source},"CALIBRATION_RECEIVER_GATE")
        sys.argv.append("--calibration-enabled")
    return receiver.main()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("status","configure","prepare","receive"))
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--host"); p.add_argument("--port", type=int); p.add_argument("--user")
    for key in ("config","delivery-pub","master-host-pub"):
        p.add_argument("--"+key, type=Path)
    a = p.parse_args()
    state = pe.private_dir(a.state)
    if a.action == "receive":
        try: return receive(state)
        except Exception:
            return 1
    if a.action == "configure":
        print(json.dumps(save(state, {"host":a.host,"port":a.port,"user":a.user})))
    elif a.action == "prepare":
        config = ex.decode(ex.private_read(a.config, 16384), 16384)
        print(json.dumps(prepare(state, config, a.delivery_pub, a.master_host_pub, Path(__file__).parents[1])))
    else:
        print(json.dumps({"master":load(state),"probe":probe(state),"last_received":last_received(state)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
