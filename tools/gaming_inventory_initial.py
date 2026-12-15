"""Collect Gaming inventory once through the existing authenticated Ubuntu RC."""
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, Request, build_opener

from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_inventory_baseline import build_baseline, generation_digest
from lib.gaming_inventory_capture import local_fingerprint
from lib.gaming_resources import ROOTS, Resource, relative_path
from lib.rclone_two_mount_journal import locked
from tools import gaming_ubuntu_mount as mount
from tools.gaming_native_reader_pilot import private_write


STATE = Path.home() / ".local/state/masqelec-gaming"
BASE = STATE / "c07-a9-inventory"
OLD = STATE / "c07-a8-inventory-recovery"
MAX_REPLY = 16 * 1024 * 1024
MAX_PROOF_BYTES = 256 * 1024


def rc(method, args):
    secret = mount.STATE / "rc.password"
    mount.protected(mount.STATE, directory=True)
    mount.protected(secret)
    token = base64.b64encode(b"gaming:" + secret.read_bytes().strip()).decode()
    request = Request(mount.RC + method, data=json.dumps(args).encode(),
                      headers={"Authorization": "Basic " + token, "Content-Type": "application/json"})
    with build_opener(ProxyHandler({}), mount.DirectOnly()).open(request, timeout=100) as response:
        raw = response.read(MAX_REPLY + 1)
    if len(raw) > MAX_REPLY:
        raise ValueError("Gaming initial inventory listing too large")
    return json.loads(raw)


def fence():
    if not mount.mount_present(require_rclone=True) or any(mount.pending().values()):
        raise ValueError("Cannot take a quiet Gaming inventory cut")
    pid = subprocess.check_output(["systemctl", "--user", "show", "gaming-cloud.service", "-P", "MainPID"],
                                  text=True, timeout=5).strip()
    if not pid.isdecimal() or int(pid) <= 0:
        raise ValueError("No stable Gaming supervisor")
    stats = mount.rpc("core/stats")
    if stats.get("transferring") or stats.get("errors") != 0:
        raise ValueError("Gaming transfers changed during inventory")
    return (pid, stats.get("transfers"), stats.get("deletes"), stats.get("renames"))


def verify_sample(listings, historical):
    roots = [path for path in (mount.CACHE / "vfs").iterdir()
             if path.name.startswith("gaming_crypt{") and path.is_dir() and not path.is_symlink()]
    if len(roots) != 1:
        return None
    candidates = {row["Path"]: row for listing in listings.values() for row in listing
                  if type(row.get("Size")) is int and 0 < row["Size"] <= MAX_PROOF_BYTES
                  and row["Path"] not in historical}
    inspected = 0
    for cached_path in roots[0].rglob("*"):
        path = cached_path.relative_to(roots[0]).as_posix()
        row = candidates.get(path)
        if row is None:
            continue
        inspected += 1
        if inspected > 32:
            return None
        local = local_fingerprint(roots[0], path)
        if local is None or local.size != row["Size"]:
            continue
        item = rc("operations/stat", {"fs": mount.REMOTE, "remote": path})["item"]
        if not item or (item["Size"], item.get("ModTime")) != (local.size, row.get("ModTime")):
            raise ValueError("Bounded Gaming sample metadata changed since listing")
        with TemporaryDirectory(dir=BASE) as folder:
            rc("operations/copyfile", {"srcFs": mount.REMOTE, "srcRemote": path,
                                      "dstFs": folder, "dstRemote": "proof"})
            sample = Path(folder) / "proof"
            with sample.open("rb") as stream:
                remote = RemoteProof("present", sample.stat().st_size, hashlib.file_digest(stream, "sha256").hexdigest())
        if remote == RemoteProof("present", local.size, local.sha256):
            return local, remote
        raise ValueError("Bounded Gaming sample changed since listing")
    return None


def main():
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    mount.protected(BASE, directory=True)
    destination = BASE / "baseline.json"
    with locked(str(BASE / "initial-cut")):
        if not destination.exists():
            journal = InventoryJournal(BASE)
            cut = journal.read()["revision"]
            history = InventoryJournal(OLD).confirmed_since(0)["operations"]
            receipts = [Resource(row["path"], row["size"], row["sha256"]) for row in history
                        if row["operation"] in ("add", "modify")]
            before = fence()
            listings = {root: rc("operations/list", {"fs": mount.REMOTE, "remote": root,
                         "opt": {"recurse": True, "filesOnly": True, "noMimeType": True, "showHash": False}})["list"] or []
                        for root in sorted(ROOTS)}
            if fence() != before:
                raise ValueError("The Gaming writer changed during the initial listing")
            current = verify_sample(listings, {item.path for item in receipts})
            after = fence()
            expected_transfers = before[1] + int(current is not None)
            if after != (before[0], expected_transfers, *before[2:]) or journal.read()["revision"] != cut:
                raise ValueError("The Gaming writer changed before the inventory commit")
            baseline = build_baseline(listings, historical_receipts=receipts, proof=current,
                                      journal_revision=cut, captured_at=datetime.now(timezone.utc).isoformat())
            baseline["collection"] = {"list_rc": len(listings), "stat_rc": int(current is not None),
                                      "content_read_rc": int(current is not None), "hash_rc": 0}
            private_write(destination, (json.dumps(baseline, sort_keys=True) + "\n").encode())
        else:
            mount.protected(destination)
            baseline = json.loads(destination.read_bytes())
            if baseline["schema"] != 1 or baseline["generation"] != generation_digest(baseline):
                raise ValueError("Stored Gaming inventory generation hash mismatch")
    entries = list(baseline["entries"].values())
    print(json.dumps({"generation": baseline["generation"], "inventoried": len(entries),
                      "verified": sum(row["state"] == "verified" for row in entries),
                      "pending": sum(row["state"] == "pending_verification" for row in entries),
                      "historical": sum("historical_sha256" in row for row in entries),
                      "excluded": baseline["excluded"], "collection": baseline["collection"]}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print("Gaming initial cut not committed (" + type(error).__name__ + ").")
        raise SystemExit(2) from None
