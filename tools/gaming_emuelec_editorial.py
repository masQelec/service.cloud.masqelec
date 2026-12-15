"""EmuELEC MASTER handoff executable. Run after the scraper closes its output."""
import argparse
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from lib import gaming_catalog as catalog
from lib.gaming_catalog_runtime import editorial_snapshot, read_file, read_handoff, schema_validator
from lib.gaming_producer import MAX_MANIFEST, bound_manifest
from lib.gaming_resources import IDENTIFIER
from lib.rclone_two_mount_journal import _private_dir, _replace_private, _sync, locked

SYSTEM = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def apply_scrape(root, system, inventory, objects):
    xml = read_handoff(root, system + "/gamelist.xml").decode("utf-8")
    if "<!DOCTYPE" in xml:
        raise ValueError("Gaming scrape must not contain a DTD")
    gamelist = ElementTree.fromstring(xml)
    if gamelist.tag != "gameList":
        raise ValueError("Invalid EmuELEC gamelist")
    games = inventory["games"]
    finished = set()
    for entry in gamelist:
        marker = entry.findtext("path", "")
        if entry.tag != "game" or not marker.startswith("./") or not marker.endswith(".cloud"):
            raise ValueError("Invalid Gaming catalogue marker")
        game_id = marker[2:-6]
        if not IDENTIFIER.fullmatch(game_id) or game_id not in games or game_id in finished:
            raise ValueError("Unknown or duplicate Gaming identity")
        finished.add(game_id)
        game = games[game_id]
        game["title"] = entry.findtext("name", "").strip()
        for xml_field, field in (("desc", "description"), ("genre", "genre")):
            value = entry.findtext(xml_field)
            if value is not None:
                game[field] = value
        for xml_field, field in (("image", "cover"), ("thumbnail", "screenshot"), ("marquee", "marquee")):
            path = entry.findtext(xml_field)
            if not path:
                continue
            path = path.removeprefix("./")
            kind = IMAGE_TYPES.get(Path(path).suffix.lower())
            raw = read_handoff(root, system + "/" + path, catalog.MEDIA_LIMIT)
            image = {"bytes": len(raw), "sha256": catalog.digest(raw), "type": kind}
            game["media"][field] = image
            objects[catalog.media_path(image)] = catalog.check_media(raw, image)
    if finished != games.keys():
        raise ValueError("Incomplete EmuELEC scrape")


def export(plan, scrapes, inbox, library_id):
    """Finalize the existing C12 snapshot using EmulationStation XML metadata."""
    _private_dir(inbox)
    snapshot = editorial_snapshot(read_file(plan))
    contract = catalog.Contract(library_id, {}, schema_validator())
    objects = {}
    platforms = snapshot["platforms"]
    for system, inventory in platforms.items():
        if not SYSTEM.fullmatch(system) or set(inventory) != {"games", "resources", "retired_games"}:
            raise ValueError("Invalid Gaming editorial platform")
        apply_scrape(scrapes, system, inventory, objects)
    contract.manifest(catalog.encode({
        "schema": catalog.FORMAT, "library_id": library_id, "revision": snapshot["revision"],
        "key_id": snapshot["key_id"], "updated_at": snapshot["updated_at"], "systems": {},
    }))
    for system, inventory in platforms.items():
        contract.catalog(catalog.encode({
            "schema": catalog.FORMAT, "library_id": library_id, "revision": snapshot["revision"],
            "system": system, **inventory,
        }), system, snapshot["revision"])
    for game_id, binding, arch, item in catalog.producer_objects(platforms):
        path = item["path"]
        raw = read_handoff(scrapes, path, MAX_MANIFEST)
        bound_manifest(game_id, binding, arch, raw)
        objects[path] = raw
    editorial = catalog.encode(snapshot)
    sha = catalog.digest(editorial)
    objects["editorial.json"] = editorial
    marker = catalog.encode({"schema": 1, "sha256": sha})
    with locked(str(inbox / "editorial-export")):
        try:
            previous_marker = read_handoff(inbox, "ready.json", 4096)
        except FileNotFoundError:
            previous_marker = None
        if previous_marker is not None:
            current = catalog.decode(previous_marker)["sha256"]
            if not isinstance(current, str) or not catalog.SHA.fullmatch(current):
                raise ValueError("Invalid current Gaming editorial generation")
            prior = read_handoff(inbox, f"generations/{current}/editorial.json")
            if catalog.digest(prior) != current:
                raise ValueError("Current Gaming editorial generation changed")
            if current != sha and snapshot["revision"] <= editorial_snapshot(prior)["revision"]:
                raise ValueError("Gaming editorial revision would go backwards")
        generations = inbox / "generations"
        generations.mkdir(mode=0o700, exist_ok=True)
        _private_dir(generations)
        target = generations / sha
        if not target.exists():
            with TemporaryDirectory(dir=generations, prefix=".scrape-") as work:
                staging = Path(work)
                for path, data in objects.items():
                    file = staging / path
                    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    _replace_private(file, data)
                for directory in sorted({directory for path in objects for directory in
                                         (staging / path).parents if directory.is_relative_to(staging)},
                                        key=lambda path: len(path.parts), reverse=True):
                    _sync(directory)
                staging.rename(target)
                _sync(generations)
        else:
            for path, data in objects.items():
                if read_handoff(generations, sha + "/" + path, len(data)) != data:
                    raise ValueError("Immutable Gaming editorial generation changed")
        if previous_marker != marker:
            _replace_private(inbox / "ready.json", marker)
    return sha


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--scrapes", type=Path, required=True)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--library-id", required=True)
    args = parser.parse_args()
    print(export(args.plan, args.scrapes, args.inbox, args.library_id))
