"""One stable inventory cut, followed by confirmed journal changes."""
from datetime import datetime
import hashlib
import json

from .gaming_inventory import RemoteProof
from .gaming_resources import ROOTS, Resource, relative_path


def generation_digest(captured):
    keys = ("schema", "captured_at", "journal_revision", "excluded", "entries")
    encoded = json.dumps({key: captured[key] for key in keys}, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def build_baseline(listings, *, historical_receipts, proof, journal_revision, captured_at, max_files=85000,
                   already_excluded=0):
    if (set(listings) != ROOTS or type(journal_revision) is not int or journal_revision < 0
            or type(max_files) is not int or max_files <= 0
            or type(already_excluded) is not int or not 0 <= already_excluded < max_files):
        raise ValueError("Incomplete Gaming inventory cut")
    historical = {item.path: item for item in historical_receipts}
    entries = {}
    folded = set()
    excluded = already_excluded
    for root, listing in sorted(listings.items()):
        for item in listing:
            if len(entries) + excluded >= max_files or item.get("IsDir") is not False:
                raise ValueError("Invalid Gaming remote listing")
            raw_path = item.get("Path")
            size = item.get("Size")
            if not isinstance(raw_path, str) or not raw_path.startswith(root + "/") or type(size) is not int or size < 0:
                raise ValueError("Incomplete Gaming remote file metadata")
            try:
                path = relative_path(raw_path)
            except ValueError:
                excluded += 1
                continue
            if path.casefold() in folded:
                raise ValueError("Ambiguous paths in the Gaming remote listing")
            folded.add(path.casefold())
            modtime = item.get("ModTime")
            if modtime is not None:
                if not isinstance(modtime, str):
                    raise ValueError("Invalid Gaming modification time")
                datetime.fromisoformat(modtime.replace("Z", "+00:00"))
            row = {"size": size, "modtime": modtime, "state": "pending_verification"}
            old = historical.get(path)
            if old is not None and old.size == size:
                row["historical_sha256"] = old.sha256
            entries[path] = row
    if proof is not None:
        local, remote = proof
        row = entries.get(local.path)
        if (row is None or local.size != row["size"]
                or remote != RemoteProof("present", local.size, local.sha256)):
            raise ValueError("Initial Gaming content proof differs from its inventory row")
        row.update(state="verified", sha256=local.sha256)
    captured = {"schema": 1, "captured_at": captured_at, "journal_revision": journal_revision,
                "excluded": excluded, "entries": entries}
    return {**captured, "generation": generation_digest(captured)}


def confirmed_inventory(baseline, changes):
    """Apply an explicit, contiguous page from InventoryJournal; never rescan."""
    entries = dict(baseline["entries"])
    revision = baseline["journal_revision"]
    for event in changes["operations"]:
        if event["revision"] != revision + 1:
            raise ValueError("Gap in Gaming inventory confirmations")
        path = relative_path(event["path"])
        if event["operation"] == "remove":
            entries.pop(path, None)
        elif event["operation"] in ("add", "modify"):
            proved = Resource(path, event["size"], event["sha256"])
            entries[path] = {"state": "verified", "size": proved.size, "sha256": proved.sha256}
        else:
            raise ValueError("Unknown Gaming inventory confirmation")
        revision += 1
    if changes["revision"] != revision:
        raise ValueError("Incomplete Gaming inventory confirmation page")
    return {"journal_revision": revision, "entries": entries}
