"""Explicit E6 one-shot sender, requires private authorization gate."""
import argparse
from pathlib import Path
from lib import gaming_port_calibration_delivery as d

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("check","send"))
    p.add_argument("--profile",type=Path,required=True)
    a=p.parse_args()
    try:
        if a.action=="check":
            d.preflight(a.profile); print("E6_CALIBRATION_SEND_PREFLIGHT=PASS")
        else: print("E6_CALIBRATION_SEND="+d.deliver(a.profile))
        return 0
    except Exception:
        print("E6_CALIBRATION_SEND=HOLD")
        return 1
if __name__=="__main__": raise SystemExit(main())
