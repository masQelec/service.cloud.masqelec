"""Full-image baseline, using the existing content-addressed lease cache.

No IPC grant, no remote loop on unverified data. Progressive profiles are
validated but not yet admitted. Caller supplies an authenticated native port,
a fenced direct stream and the existing session lifecycle.
"""
from . import gaming_squashfs_manifest as manifest
from . import native_port_manifest as native
from .gaming_cache import CacheSpaceError
from .gaming_resources import Resource


def prepare(cache, raw, port, public, target, boot, session, generation, fetch):
    body = manifest.authenticate(raw, port, public)
    native.require(body["schema"] == manifest.SCHEMA, "SQUASHFS_VERITY_PROVIDER_HOLD")
    native.require(target in body["profiles"], "SQUASHFS_TARGET")
    config = body["profiles"][target]
    native.require(config["strategy"] == "PRELOAD_FULL", "SQUASHFS_PROGRESSIVE_HOLD")
    image = body["image"]
    resource = Resource(image["path"], image["bytes"], image["sha256"])
    # Cache.prepare serializes space admission and download, pins by digest,
    # and makes the complete object durable before publishing the lease.
    try:
        tree = cache.prepare(boot, session, [resource], fetch, generation=generation)
    except CacheSpaceError:
        return {"result": "USB_REQUIRED"}
    return {"result": "VERIFIED_IMAGE", "image": tree / resource.path,
            "bytes": resource.size, "sha256": resource.sha256}
