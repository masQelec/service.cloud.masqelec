#!/usr/bin/env python3
"""Operator-only recovery of local evidence outbox (no network or release)."""
import argparse
import json
import os
from types import SimpleNamespace
from lib import gaming, gaming_editorial, gaming_navigation, quiesce
from lib import gaming_runtime_evidence_export as export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action",required=True)
    commands.add_parser("recover")
    retry = commands.add_parser("retry-latest")
    retry.add_argument("--reservation",required=True)
    args = parser.parse_args()
    try:
        if os.geteuid() != 0 or gaming_editorial.role() != "MASTER":
            raise ValueError("MASTER_REQUIRED")
        owner = SimpleNamespace(root=quiesce.ROOT,profile=gaming_navigation.PROFILE)
        if args.action == "recover":
            outbox = export.Outbox(owner.profile,export.load_key(owner.profile))
            result = outbox.recover()
            print(json.dumps(result,sort_keys=True))
            return int(bool(result["blocked"]))
        result = export.retry_latest(owner,gaming.BOOT.read_text().strip(),args.reservation)
        print(result)
        return int(result not in ("EXPORTED","EXISTS","RECOVERED"))
    except Exception:
        print("EVIDENCE_EXPORT_BLOCKED")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
