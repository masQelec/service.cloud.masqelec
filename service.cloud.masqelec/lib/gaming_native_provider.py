"""G10: native owner inside the existing IPC dispatcher, opt-in MASTER NG only."""
import os
from pathlib import Path

from . import gaming, gaming_mixed as mixed, gaming_native_protocol as protocol
from . import gaming_native_fuse as fuse, gaming_arcade_runtime as arcade
from . import gaming_editorial, gaming_remote_direct as direct
from . import quiesce as q

# Volatile, boot-bound, root-only marker. It is never created by an installer,
# catalogue update, backend startup, or ordinary user setting.
PILOT = "native-tree-pilot-v1"


def enabled(boot):
    return (os.geteuid() == 0 and fuse.target() == "NG"
            and gaming_editorial.role() == "MASTER"
            and q.read_state(q.ROOT, PILOT) == {"boot": boot, "extension": protocol.EXTENSION}
            and fuse.available())


def factory(request):
    worker = arcade.active()
    if worker is None:
        return None
    boot = gaming.BOOT.read_text().strip()
    if request.get("operation") in ("capabilities", "view", "prepare"):
        if not enabled(boot):
            return None
        owner = mixed.configured(boot)
        if not isinstance(owner, direct.Direct):
            return None
        # A capability grant requires an authenticated generation-bound object,
        # not merely runtime presence or an unsigned port row.
        from . import gaming_native_catalog as nc, gaming_navigation as nav
        if nc.embedded(direct.document(), nav.navigation_key()) is None:
            return None
    else:
        # Revoking the grant must not strand an admitted reservation. Exact
        # journal matching and process/mount proofs remain in NativeOwner.
        rid = request["reservation"]
        state = q.read_state(q.ROOT, mixed.GAME)
        retired = q.read_state(q.ROOT, "mixed-retired-" + rid)
        from .gaming_native_runtime import same
        if request["boot"] != boot:
            raise mixed.Denied("BOOT_MISMATCH")
        if not (same(state, request) or same(retired, request)):
            if any(row and row.get("native") and row.get("reservation") == rid
                   and row.get("session") == request["session"] for row in (state, retired)):
                raise mixed.Denied("NATIVE_SELECTION_UNVERIFIED")
            return None
        owner = direct.Direct(boot)
    owner.can_project = lambda: enabled(boot) and Path(mixed.projection.SYSTEMD_RUN).is_file()
    return owner.native_candidate()


def handle(request):
    # Legacy CLI still calls mixed.handle_request and cannot grant a native
    # provider outside of the managed daemon's existing worker scope.
    if request.get("extensions") != [protocol.EXTENSION]:
        return mixed.handle_request(request)
    return protocol.candidate_handler(lambda: factory(request), mixed.handle_request)(request)
