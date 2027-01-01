"""E2 native-tree/1 request contract. Validation does not grant capabilities."""
import re
import subprocess
from . import gaming, gaming_navigation as nav, gaming_native_navigation as nn

VERSION = "gaming-mixed/1"
EXTENSION = "native-tree/1"
SQUASHFS = "native-squashfs/1"
SQUASH_EXTENSIONS = [EXTENSION, SQUASHFS]

def recognized(request):
    return isinstance(request, dict) and request.get("extensions") in ([EXTENSION], SQUASH_EXTENSIONS)

def squash(request):
    return request.get("extensions") == SQUASH_EXTENSIONS or request.get("native_transport") == SQUASHFS

def extensions(state):
    return list(SQUASH_EXTENSIONS) if squash(state) else [EXTENSION]
OPERATIONS = frozenset({"prepare", "status", "handoff", "attach", "cancel", "release", "reconcile"})
IDENTITY = ("boot", "session", "library", "generation", "system", "game", "reservation", "native")
FIELDS = frozenset({"port_id", "variant", "resource_revision", "manifest_digest"})
SHA = re.compile("[0-9a-f]{64}")
PORT = re.compile("[a-z0-9][a-z0-9-]{0,63}")
VARIANT = re.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def validate(request):
    if (not isinstance(request, dict) or request.get("version") != VERSION
            or not recognized(request)):
        raise ValueError("NATIVE_PROTOCOL_INVALID")
    common = {"version", "operation", "extensions"}
    if request.get("operation") == "capabilities" and set(request) == common:
        return
    # Proposed explicit follow-up to the ordinary extended open. It never
    # creates or upgrades a pin and is not granted by default.
    if request.get("operation") == "view" and set(request) == common | {"boot", "session"}:
        if all(gaming.uuid_text(request[key]) for key in ("boot", "session")):
            return
        raise ValueError("NATIVE_PROTOCOL_INVALID")
    if request.get("operation") not in OPERATIONS or set(request) != common | set(IDENTITY):
        raise ValueError("NATIVE_PROTOCOL_INVALID")
    try:
        if not all(gaming.uuid_text(request[key]) for key in ("boot", "session", "reservation")):
            raise ValueError("NATIVE_PROTOCOL_INVALID")
    except (ValueError, AttributeError):
        raise ValueError("NATIVE_PROTOCOL_INVALID") from None
    if (request["library"] != nav.LIBRARY or request["system"] != "ports"
            or not nav.fullmatch(SHA, request["generation"])):
        raise ValueError("NATIVE_PROTOCOL_INVALID")
    identity = request["native"]
    if (not isinstance(identity, dict) or set(identity) != FIELDS
            or not nav.fullmatch(PORT, identity["port_id"]) or not nav.fullmatch(VARIANT, identity["variant"])
            or not all(nav.fullmatch(SHA, identity[k]) for k in ("resource_revision", "manifest_digest"))
            or request["game"] != nn.game_id(request["library"], identity["port_id"], identity["variant"])):
        raise ValueError("NATIVE_SELECTION_UNVERIFIED")


def blocked(request):
    """No journal, reservation, FUSE, or capability mutation. Safe until G8."""
    try:
        validate(request)
    except (ValueError, TypeError):
        return {"result":"BLOCKED", "reason":"NATIVE_PROTOCOL_INVALID"}
    result = {"result":"BLOCKED", "reason":"NATIVE_CAPABILITY_UNAVAILABLE"}
    result.update(echo(request))
    return result


def echo(request):
    if request["operation"] == "capabilities":
        return {}
    keys = ("boot", "session") if request["operation"] == "view" else IDENTITY
    return {"extensions": extensions(request), **{k: request[k] for k in keys}}


def candidate_handler(factory, legacy):
    """Shared E2 handler; the caller must supply an admitted NativeOwner.

    The legacy CLI remains HOLD. G10's daemon uses the boot-bound MASTER NG
    pilot factory; fixtures may inject an isolated owner. No production grant.
    """
    from . import gaming_mixed as mixed, gaming_native_tree as tree
    from . import native_port_manifest as native

    def handle(request):
        if not recognized(request):
            return legacy(request)
        try:
            validate(request)
        except (ValueError, TypeError):
            return {"version": VERSION, "result": "BLOCKED", "reason": "NATIVE_PROTOCOL_INVALID"}
        identity = echo(request)
        try:
            controller = factory()
            op = request["operation"]
            if controller is None or not controller.require_native_view:
                raise mixed.Denied("NATIVE_CAPABILITY_UNAVAILABLE")
            if op in ("capabilities", "view", "prepare") and (
                    controller.worker is None or not controller.owner.can_project()):
                raise mixed.Denied("NATIVE_CAPABILITY_UNAVAILABLE")
            if op == "capabilities":
                value = {"result": "OK", "gaming": 1, "capabilities": [VERSION],
                         "preparation": ["REMOTE_READ"], "extensions": [EXTENSION],
                         "native_limits": {"entries": 10000, "manifest_bytes": native.LIMIT,
                                           "max_file_bytes": 2**34, "integrity": ["FILE_SHA256"],
                                           "readonly": True, "cache_bytes": tree.CACHE_MAX}}
                if squash(request):
                    from . import gaming_squashfs_runtime as sr
                    value.update(extensions=extensions(request), native_limits=sr.limits())
            elif request["boot"] != controller.owner.boot:
                raise mixed.Denied("BOOT_MISMATCH")
            elif op == "view":
                value = {"result": "OK", **controller.view_candidate(request["session"]), **identity}
            elif op == "prepare":
                value = controller.prepare(request)
            else:
                value = controller.control(request)
            if any(value.get(k) != v for k, v in identity.items()):
                raise mixed.Denied("NATIVE_RESERVATION_UNVERIFIED")
        except BlockingIOError:
            value = {"result": "BLOCKED", "reason": "BUSY", **identity}
        except mixed.Denied as error:
            value = {"result": "BLOCKED", "reason": str(error), **identity}
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
            value = {"result": "BLOCKED", "reason": "NATIVE_RESERVATION_UNVERIFIED", **identity}
        return {"version": VERSION, **value}
    return handle
