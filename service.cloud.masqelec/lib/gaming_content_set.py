"""The exact launch closure negotiated by gaming-mixed/1."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import re

from .gaming_cache import DISC_PLAYLIST
from .gaming_resources import Resource
from .gaming_verifier import launch_resource_ids

CAPABILITY = "content-set/1"
LIMITS = {"local_bytes": 512 * 1024**2, "reserve_bytes": 64 * 1024**2, "resources": 32}
LOCAL = {"LOCAL_TECHNICAL", "LOCAL_PREPARATION", "FULL_LOCAL_FALLBACK"}
EXTENSION = re.compile(r"[a-z0-9][a-z0-9_-]{0,15}")


@dataclass(frozen=True)
class ContentSet:
    strategy: str
    entrypoint: str
    resources: dict


def format_fields(item):
    suffix = PurePosixPath(item["path"]).suffix.lstrip(".").lower()
    extension = suffix if EXTENSION.fullmatch(suffix) else None
    return {"extension": extension, "format": item.get("format") or extension}


def validate_format(item):
    fields = format_fields(item)
    if "extension" in item and item["extension"] != fields["extension"]:
        raise ValueError("Signed Gaming extension differs from path")


def resolve(game, resources, limits):
    launch = game["launch"]
    if "port_script" in launch:
        raise ValueError("PORT_PROFILE_REQUIRED")
    ids = launch_resource_ids(launch)
    if not 0 < len(ids) <= limits["resources"]:
        raise ValueError("PREPARATION_UNSUPPORTED")
    selected = {key: resources[key] for key in ids}
    unique = {}
    for item in selected.values():
        Resource(item["path"], item["bytes"], item["sha256"])
        validate_format(item)
        if item.get("strategy") != "REMOTE_READ":
            if (item.get("strategy") not in LOCAL
                    or (item["kind"] == "bios") != (item["strategy"] == "LOCAL_TECHNICAL")):
                raise ValueError("PREPARATION_UNSUPPORTED")
            unique[item["sha256"]] = item["bytes"]
    if sum(unique.values()) > limits["local_bytes"]:
        raise ValueError("CACHE_BUDGET")
    modes = {item["strategy"] for item in selected.values()}
    if "REMOTE_READ" in modes:
        strategy = "REMOTE_READ"
    elif "FULL_LOCAL_FALLBACK" in modes:
        strategy = "FULL_LOCAL_FALLBACK"
    else:
        strategy = "LOCAL_PREPARATION"
    entrypoint = DISC_PLAYLIST if "discs" in launch else selected[launch["primary"]]["path"]
    if entrypoint != DISC_PLAYLIST and format_fields({"path": entrypoint})["extension"] == "m3u":
        raise ValueError("PREPARATION_UNSUPPORTED")
    return ContentSet(strategy, entrypoint, selected)


def limits(record):
    if record is None:
        return LIMITS.copy()
    ceilings = {"local_bytes": 32 * 1024**3, "reserve_bytes": 8 * 1024**3, "resources": 64}
    if set(record) != set(LIMITS) or any(
            type(value) is not int or not 1 <= value <= ceilings[key] for key, value in record.items()):
        raise ValueError("Invalid Gaming limits")
    return record
