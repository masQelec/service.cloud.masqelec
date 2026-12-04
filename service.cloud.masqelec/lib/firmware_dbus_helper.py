"""Read-only isolated logind probe. No reboot command or arbitrary arguments."""
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 1:
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from lib.firmware_reboot import DBusReadOnly
    print(DBusReadOnly().decision().status, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
