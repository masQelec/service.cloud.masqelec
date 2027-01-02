"""E2 native navigation identity and authenticated candidate reader.

Not an activation path. Legacy resolver validation deliberately stays strict
until all mixed/desktop/download consumers have been migrated.
"""
from . import gaming_catalog as c, gaming_navigation as nav
from . import gaming_native_catalog as nc, native_port_manifest as native


def game_id(library, port_id, variant):
    return "gc-" + native.sha("\0".join((library, port_id, variant)).encode("utf-8"))[:32]


def local_id(port_id, variant):
    return "np-" + native.sha("\0".join((port_id, variant)).encode("utf-8"))[:32]


def row(port):
    port = native.validate(port)
    return {"platform": "ports", "format": "native", "availability": "UNVERIFIED",
            "resource_revision": port["revision"], "title": port["title"],
            "description": "", "images": {}}


def is_native(item):
    return item.get("format") == "native"


TECHNICAL_FIELDS = frozenset(("platform", "format", "availability", "resource_revision"))
PRESENTATION_FIELDS = frozenset(("title", "description", "images"))
OPTIONAL_EDITORIAL = nav.EDITORIAL


def technical_row(item):
    """Validate the exact native row shape; return only admission fields.

    Full generation/index signature verification remains the caller's duty.
    No unrecognized field or ROM resolver path may be discarded here.
    """
    required = TECHNICAL_FIELDS | PRESENTATION_FIELDS
    native.require(isinstance(item, dict) and required <= item.keys()
                   and item.keys() <= required | OPTIONAL_EDITORIAL,
                   "NATIVE_NAVIGATION_ROW")
    native.require(item["platform"] == "ports" and item["format"] == "native"
                   and item["availability"] == "UNVERIFIED"
                   and nav.fullmatch(c.SHA, item["resource_revision"]),
                   "NATIVE_NAVIGATION_ROW")
    native.require(nav.text(item["title"], 256)
                   and nav.text(item["description"], 4096, empty=True)
                   and isinstance(item["images"], dict)
                   and item["images"].keys() <= nav.MEDIA
                   and all(nav.image_descriptor(v) for v in item["images"].values())
                   and nav.editorial_fields(item) == {k: item[k] for k in OPTIONAL_EDITORIAL if k in item},
                   "NATIVE_NAVIGATION_EDITORIAL")
    return {k: item[k] for k in TECHNICAL_FIELDS}


def technical_rows(index):
    """Keep the game IDs in the comparison; reject added/removed native rows."""
    return {gid: technical_row(item) for gid, item in index["games"].items() if is_native(item)}


def verify_parts(manifest, index, resolver, binding, raw, *, public=None):
    """Authenticate the index, resolver and native envelope as one unit."""
    manifest = nav.manifest(c.encode(manifest))
    nav.validate_index(c.checked_bytes(c.encode(index), manifest["bytes"],
                                      manifest["generation"], nav.LIMIT))
    nav.authenticate_binding(manifest, resolver, binding, public_key=public)
    public = nav.navigation_key() if public is None else public
    port = nc.authenticate(raw, manifest, public)["port"]
    gid = game_id(manifest["library"], port["port_id"], port["variant"])
    games = index["games"]
    native.require({g for g,v in games.items() if is_native(v)} == {gid},
                   "NATIVE_NAVIGATION_SET")
    native.require(technical_row(games[gid]) == technical_row(row(port)), "NATIVE_NAVIGATION_ROW")
    ordinary = dict(index, games={g:v for g,v in games.items() if g != gid})
    nav.validate_resolver(manifest, ordinary, resolver)
    return port


def verify(transport, public):
    """Authenticate ordinary resolution and the native selection together."""
    manifest = nav.manifest(c.fetch(transport, nav.MANIFEST, 4096))
    index = nav.complete(transport, manifest)
    resolver = c.decode(c.fetch(transport, nav.resolver_path(manifest), nav.LIMIT))
    binding = c.decode(c.fetch(transport, nav.binding_path(manifest), 4096))
    raw = c.fetch(transport, nc.object_path(manifest), nc.LIMIT)
    port = verify_parts(manifest, index, resolver, binding, raw, public=public)
    return manifest, index, resolver, port, raw
