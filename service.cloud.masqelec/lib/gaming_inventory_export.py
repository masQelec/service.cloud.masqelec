"""Private authenticated inventory mapping for editorial producers."""

import os
import stat
from pathlib import Path

from . import gaming_catalog as c
from . import gaming_editorial
from . import gaming_navigation as nav
from .rclone_two_mount_journal import _private_dir, _replace_private


def build_mapping(view):
    if not isinstance(view, dict):
        raise ValueError("Missing authenticated inventory")

    if not {"manifest", "index", "resolver", "binding"} <= view.keys():
        raise ValueError("Unsigned inventory")

    manifest = nav.manifest(c.encode(view["manifest"]))
    indexed = view["index"]
    resolver = view["resolver"]

    nav.validate_index(
        c.checked_bytes(
            c.encode(indexed),
            manifest["bytes"],
            manifest["generation"],
            nav.LIMIT,
        )
    )

    nav.validate_resolver(manifest, indexed, resolver)
    nav.authenticate_binding(manifest, resolver, view["binding"])

    games = {}

    for gc_id, path in sorted(resolver["paths"].items()):
        if not path.startswith("roms/"):
            continue

        revision = indexed["games"][gc_id]["resource_revision"]

        if path in games:
            raise ValueError("Duplicate inventory path")

        games[path] = {
            "gc_id": gc_id,
            "resource_revision": revision,
        }

    return {
        "library": resolver["library"],
        "generation": manifest["generation"],
        "games": games,
    }


def export_mapping():
    if os.geteuid() != 0:
        raise PermissionError("Root producer required")

    if gaming_editorial.role() != "MASTER":
        raise PermissionError("MASTER producer required")

    store = nav.Store(nav.PROFILE)

    destination = store.directory / "producer-export"
    destination.mkdir(mode=0o700, exist_ok=True)
    _private_dir(destination)

    target = destination / "inventory-mapping.json"

    view = store.read()
    mapping = build_mapping(view)

    with store.media_pins().lock():
        current = store._read_uncached()

        if current != view:
            raise RuntimeError("Inventory changed during export")

        _replace_private(target, c.encode(mapping))

    info = target.lstat()

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise PermissionError("Unsafe export permissions")

    return target, mapping


def main():
    target, mapping = export_mapping()

    print("EXPORT=" + str(target))
    print("GENERATION=" + mapping["generation"])
    print("GAMES=" + str(len(mapping["games"])))
    print("PRIVATE_EXPORT=PASS")


if __name__ == "__main__":
    main()
