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


def verify(transport, public):
    """Authenticate ordinary resolution and the native selection together.

    No native path exists in the ROM resolver. The full index hash remains
    bound by the standard signed resolution envelope.
    """
    manifest = nav.manifest(c.fetch(transport, nav.MANIFEST, 4096))
    index = nav.complete(transport, manifest)
    resolver = c.decode(c.fetch(transport, nav.resolver_path(manifest), nav.LIMIT))
    nav.authenticate_binding(manifest, resolver,
        c.decode(c.fetch(transport, nav.binding_path(manifest), 4096)), public_key=public)
    raw = c.fetch(transport, nc.object_path(manifest), nc.LIMIT)
    port = nc.authenticate(raw, manifest, public)["port"]
    gid = game_id(manifest["library"], port["port_id"], port["variant"])
    games = index["games"]
    native.require({g for g,v in games.items() if is_native(v)} == {gid},
                   "NATIVE_NAVIGATION_SET")
    item = games[gid]
    # The producer's minimal row is exact. Editorial changes require a
    # later explicitly reviewed contract; do not silently accept new fields.
    native.require(item == row(port), "NATIVE_NAVIGATION_ROW")
    ordinary = dict(index, games={g:v for g,v in games.items() if g != gid})
    nav.validate_resolver(manifest, ordinary, resolver)
    return manifest, index, resolver, port, raw
