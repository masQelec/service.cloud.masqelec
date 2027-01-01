"""Restricted SSH forced-command receiver: durable P5 import, then HMAC ACK."""
import argparse
import os
from pathlib import Path
import sys
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as delivery
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as release


def receive(raw,store,keys,pins,receiver):
    ex.require(type(receiver) is str and ex.LABEL.fullmatch(receiver),"DELIVERY_RECEIVER")
    eid,body=pe.authenticate(raw,keys,pins)
    key=(body["provenance"]["producer_id"],body["provenance"]["key_id"])
    # Existing ledger transactions deduplicate ID and report hash across producers.
    result=pe.import_report(store,raw,keys,pins,delivered=True)
    ex.require(result["evidence_id"]==eid,"DELIVERY_IMPORT_ID")
    ex._sync(store)
    return delivery.receipt(raw,keys[key],receiver)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("store","credentials","pins"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--receiver-id",required=True)
    args=parser.parse_args()
    try:
        ex.require(os.environ.get("SSH_ORIGINAL_COMMAND")==delivery.COMMAND,"DELIVERY_COMMAND")
        store=pe.private_dir(args.store)
        ex.require(store.name=="port-profile-lab-v1" and not any(store.is_relative_to(p.resolve())
                   for p in (Path.home()/"GitHub",Path.home()/"GamingCloud",Path(__file__).parents[1])),
                   "DELIVERY_LEDGER_LOCATION")
        for path in (args.credentials,args.pins):
            ex.require(path.is_absolute() and path.resolve(strict=True)==path
                       and not any(path.is_relative_to(p.resolve()) for p in
                                   (Path.home()/"GitHub",Path.home()/"GamingCloud",Path(__file__).parents[1],store)),
                       "DELIVERY_TRUST_LOCATION")
        keys=pe.credentials_map(release.private_json(args.credentials,65536))
        pins=release.private_json(args.pins,1024**2)
        ex.require(type(pins) is list and 0<len(pins)<=512,"DELIVERY_PINS")
        raw=sys.stdin.buffer.read(ex.MAX_BYTES+1)
        ex.require(0<len(raw)<=ex.MAX_BYTES,"DELIVERY_SIZE")
        sys.stdout.buffer.write(receive(raw,store,keys,pins,args.receiver_id))
        return 0
    except Exception:
        # Never echo incoming bytes, paths, credentials or private exceptions.
        print("EVIDENCE_RECEIVE_BLOCKED",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())

