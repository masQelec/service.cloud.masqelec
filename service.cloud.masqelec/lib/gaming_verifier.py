"""Private handoff from an authenticated catalog to the Gaming resource cache."""
from dataclasses import dataclass
from pathlib import Path

from .gaming_resources import IDENTIFIER, Resource

REASON = "CLOUD_RESOURCE_UNVERIFIED"
V1_MAX_RESOURCES = 16


@dataclass(frozen=True)
class VerifiedResources:
    boot: str
    session: str
    tree: Path
    entrypoint: str
    port: bool


def prepare_cloud(catalog, cache, fetch, *, boot, session, system, game_id, resource_ids):
    """Prepare an exact selection. Call before v1 and outside its drain deadline."""
    if not all(isinstance(value, str) and IDENTIFIER.fullmatch(value)
               for value in (boot, session, system, game_id)):
        raise ValueError(REASON)
    if (not isinstance(resource_ids, (list, tuple)) or not 1 <= len(resource_ids) <= V1_MAX_RESOURCES
            or not all(isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in resource_ids)
            or len(set(resource_ids)) != len(resource_ids)):
        raise ValueError(REASON)
    launch, descriptors = catalog.verified_selection(system, game_id)
    port = "port_script" in launch
    if port:
        primary = launch["port_script"]
        required = (primary, *launch["dependencies"], *launch["bios"])
    elif "discs" in launch:
        primary = launch["discs"][0]
        required = (*launch["discs"], *launch["bios"])
    else:
        primary = launch["primary"]
        required = (primary, *launch["bios"])
    if set(resource_ids) != set(required):
        raise ValueError(REASON)
    resources = tuple(Resource(descriptors[key]["path"], descriptors[key]["bytes"], descriptors[key]["sha256"])
                      for key in dict.fromkeys(required))
    view = cache.prepare(boot, session, resources, fetch)
    return VerifiedResources(boot, session, view, descriptors[primary]["path"], port)
