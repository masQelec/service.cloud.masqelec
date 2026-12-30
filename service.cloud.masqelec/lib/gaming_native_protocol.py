"""E2 native-tree/1 request contract. Validation does not grant capabilities."""
import re
from . import gaming, gaming_navigation as nav, gaming_native_navigation as nn

VERSION = "gaming-mixed/1"
EXTENSION = "native-tree/1"
OPERATIONS = frozenset({"prepare", "status", "handoff", "attach", "cancel", "release", "reconcile"})
IDENTITY = ("boot", "session", "library", "generation", "system", "game", "reservation", "native")
FIELDS = frozenset({"port_id", "variant", "resource_revision", "manifest_digest"})
SHA = re.compile("[0-9a-f]{64}")
PORT = re.compile("[a-z0-9][a-z0-9-]{0,63}")
VARIANT = re.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def validate(request):
    if (not isinstance(request, dict) or request.get("version") != VERSION
            or request.get("extensions") != [EXTENSION]):
        raise ValueError("NATIVE_PROTOCOL_INVALID")
    common = {"version", "operation", "extensions"}
    if request.get("operation") == "capabilities" and set(request) == common:
        return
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
    if request["operation"] != "capabilities":
        result.update(extensions=[EXTENSION], **{k:request[k] for k in IDENTITY})
    return result
