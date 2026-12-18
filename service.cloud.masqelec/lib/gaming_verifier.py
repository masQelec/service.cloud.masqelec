"""Private handoff from an authenticated catalog to the Gaming resource cache."""
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore

from .gaming_cache import DISC_PLAYLIST
from .gaming_discs import DESCRIPTORS, SELF_CONTAINED, disc_dependencies
from .gaming_resources import IDENTIFIER, SHA256, Resource

REASON = "CLOUD_RESOURCE_UNVERIFIED"
V1_MAX_RESOURCES = 16


@dataclass(frozen=True)
class VerifiedResources:
    boot: str
    session: str
    tree: Path
    entrypoint: str
    port: bool
    generation: str | None = None


class LaunchBudget:
    """One instance owned by the v2 preparer, shared by its requests."""
    def __init__(self, *, max_files, max_bytes, max_concurrent):
        if not all(type(value) is int and value > 0 for value in (max_files, max_bytes, max_concurrent)):
            raise ValueError("Invalid Gaming launch budget")
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.slots = BoundedSemaphore(max_concurrent)


def launch_resource_ids(launch):
    """The signed closure, in launch order with shared resources counted once."""
    if "port_script" in launch:
        primary = launch["port_script"]
        required = (primary, *launch["dependencies"], *launch["bios"])
    elif "discs" in launch:
        primary = launch["discs"][0]
        required = (*launch["discs"], *launch["bios"])
    else:
        primary = launch["primary"]
        required = (primary, *launch["bios"])
    sidecars = launch.get("disc_files", {})
    unique = dict.fromkeys(required)
    for key in required:
        unique.update(dict.fromkeys(sidecars.get(key, ())))
    return tuple(unique)


def _selection(catalog, *, boot, session, system, game_id, resource_ids, max_files, generation=None):
    if not all(isinstance(value, str) and IDENTIFIER.fullmatch(value)
               for value in (boot, session, system, game_id)):
        raise ValueError(REASON)
    if resource_ids is not None and (not isinstance(resource_ids, (list, tuple))
            or not 1 <= len(resource_ids) <= max_files
            or not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in resource_ids)
            or len(set(resource_ids)) != len(resource_ids)):
        raise ValueError(REASON)
    generation_guard = {} if generation is None else {"expected_generation": generation}
    launch, descriptors = catalog.verified_selection(system, game_id, **generation_guard)
    if generation is None and (resource_ids is None or "disc_files" in launch):
        raise ValueError(REASON)
    required = launch_resource_ids(launch)
    if len(required) > max_files or (resource_ids is not None and set(resource_ids) != set(required)):
        raise ValueError(REASON)
    primary = launch["discs"][0] if "discs" in launch else launch.get("port_script", launch.get("primary"))
    resources = tuple(Resource(descriptors[key]["path"], descriptors[key]["bytes"], descriptors[key]["sha256"])
                      for key in required)
    return launch, descriptors, primary, resources


def prepare_cloud(catalog, cache, fetch, *, boot, session, system, game_id, resource_ids):
    """Prepare the existing v1 lab selection before the drain deadline."""
    launch, descriptors, primary, resources = _selection(
        catalog, boot=boot, session=session, system=system, game_id=game_id,
        resource_ids=resource_ids, max_files=V1_MAX_RESOURCES)
    view = cache.prepare(boot, session, resources, fetch)
    return VerifiedResources(boot, session, view, descriptors[primary]["path"], "port_script" in launch)


def prepare_catalog_launch(catalog, cache, fetch, *, budget, boot, session, generation, system, game_id,
                           resource_ids=None, local_preparation=False):
    """Prepare a v2 LAB launch without altering gaming-v1 or starting an engine."""
    if not isinstance(generation, str) or not SHA256.fullmatch(generation) or not budget.slots.acquire(blocking=False):
        raise ValueError(REASON)
    try:
        if local_preparation and resource_ids is None:
            raise ValueError(REASON)
        max_files = min(budget.max_files, V1_MAX_RESOURCES) if local_preparation else budget.max_files
        launch, descriptors, primary, resources = _selection(
            catalog, boot=boot, session=session, system=system, game_id=game_id,
            resource_ids=resource_ids, max_files=max_files, generation=generation)
        if local_preparation:
            if "port_script" in launch:
                raise ValueError(REASON)
            for key in launch_resource_ids(launch):
                item = descriptors[key]
                strategy = item.get("strategy")
                permitted = strategy == "LOCAL_PREPARATION" or (
                    item["kind"] == "bios" and strategy == "LOCAL_TECHNICAL")
                if item["kind"] not in ("rom", "disc", "disc_file", "bios") or not permitted:
                    raise ValueError(REASON)
        if sum(item.size for item in resources) > budget.max_bytes:
            raise ValueError(REASON)
        discs = tuple(descriptors[key]["path"] for key in launch.get("discs", ()))
        port = "port_script" in launch
        primary_path = descriptors[primary]["path"]
        verified_descriptors = disc_dependencies(launch, descriptors)
        if (any(Path(path).suffix.lower() not in SELF_CONTAINED | DESCRIPTORS for path in discs)
                or not port and Path(primary_path).suffix.lower() == ".m3u"):
            raise ValueError(REASON)
        view = cache.prepare(boot, session, resources, fetch, discs=discs,
                             descriptors=verified_descriptors, generation=generation)
        return VerifiedResources(boot, session, view, DISC_PLAYLIST if discs else primary_path, port, generation)
    finally:
        budget.slots.release()
