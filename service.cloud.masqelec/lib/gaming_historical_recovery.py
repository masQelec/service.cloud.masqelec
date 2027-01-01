"""Cross-boot absence proof for the Direct controller; never retire live state."""
from contextlib import ExitStack
import os
import stat
import subprocess

from . import gaming, gaming_local_pilot, gaming_media_pins, gaming_navigation, quiesce as q
from .gaming_mixed import Denied, EXCLUSIVE, GAME, VIEW
from .rclone_two_mount_journal import _private_dir, locked

RESOURCES = ("mixed_reservation", "mixed_view", "technical_pins", "editorial_pins", "projection")


def exists(path):
    # Unlike Path.exists(), a dangling symlink or an inaccessible path
    # cannot be mistaken for an absent resource.
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def directory(path, *, private=True):
    if not exists(path):
        return False
    if private:
        _private_dir(path)
    else:
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022):
            raise ValueError("Unsafe Gaming profile")
    return True


def runtime_clear(controller):
    root = controller.root
    state = q.read_state(root, gaming.SESSION)
    if state is not None and (state.get("mode") != "NORMAL"
                              or not gaming.uuid_text(state.get("id"))
                              or not gaming.uuid_text(state.get("boot_id"))):
        raise Denied("SESSION_ACTIVE")
    if q._token(root) is not None:
        raise Denied("SESSION_ACTIVE")
    if q.read_state(root, GAME) is not None:
        raise Denied("RESERVATION_ACTIVE")
    # A residual view is not evidence that the old session closed. Do not
    # remove even an expired or unrelated view in this recovery operation.
    if q.read_state(root, VIEW) is not None:
        raise Denied("RESERVATION_ACTIVE")


def technical_clear(profiles, ids, stack):
    checked = []
    try:
        for profile in profiles:
            root = profile / "gaming-resources-v1"
            present = directory(profile, private=False) and directory(root)
            if present:
                stack.enter_context(locked(str(root / "transaction")))
            checked.append((profile, root, present))

        def verify():
            for profile, root, present in checked:
                if (directory(profile, private=False) and directory(root)) != present:
                    raise Denied("TECHNICAL_RESOURCES_UNVERIFIED")
                if present and directory(root / "sessions"):
                    sessions = root / "sessions"
                    if (any(exists(sessions / value) for value in ids)
                            or any(path.name.startswith(".stage-") for path in sessions.iterdir())):
                        raise Denied("TECHNICAL_RESOURCES_UNVERIFIED")

        verify()
        return verify
    except BlockingIOError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise Denied("TECHNICAL_RESOURCES_UNVERIFIED") from error


def editorial_clear(profile, ids, historical_boot, stack):
    path = profile / gaming_navigation.DIRECTORY
    try:
        present = directory(profile, private=False) and directory(path)
        pins = gaming_media_pins.Pins(path) if present else None
        if pins is not None:
            stack.enter_context(pins.lock())

        def verify():
            if (directory(profile, private=False) and directory(path)) != present:
                raise Denied("EDITORIAL_PINS_UNVERIFIED")
            if pins is not None:
                for session, pin in pins.load().items():
                    if (session in ids or pin["boot_id"] == historical_boot
                            or not gaming.uuid_text(pin["boot_id"])):
                        raise Denied("EDITORIAL_PINS_UNVERIFIED")

        verify()
        return verify
    except BlockingIOError:
        raise
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise Denied("EDITORIAL_PINS_UNVERIFIED") from error


def prove_idle(controller):
    try:
        kodi = controller.recovery()
        game = controller.probe()
        if (not isinstance(kodi, str) or len(kodi) != 32
                or any(ch not in "0123456789abcdef" for ch in kodi)
                or kodi == "0" * 32 or game[0] != "EXITED"):
            raise Denied("RECOVERY_UNVERIFIED")
        return kodi
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError) as error:
        raise Denied("RECOVERY_UNVERIFIED") from error


def reconcile(controller, request):
    historical = request["historical_boot"]
    if historical == controller.boot:
        raise Denied("HISTORICAL_BOOT_INVALID")
    ids = (request["session"], request["reservation"])
    if ids[0] == ids[1]:
        raise Denied("CONTROLLER_UNVERIFIED")
    # The boot is read from the kernel by handle_request and checked again
    # under the same runtime locks used by ordinary mixed control.
    with q._lock("mixed-work", EXCLUSIVE, controller.root):
        with q._lock("admission", EXCLUSIVE, controller.root), ExitStack() as stack:
            if gaming.BOOT.read_text().strip() != controller.boot:
                raise Denied("BOOT_MISMATCH")
            runtime_clear(controller)
            kodi = prove_idle(controller)
            technical = technical_clear(
                (controller.profile, gaming_local_pilot.PROFILE), ids, stack)
            editorial = editorial_clear(controller.profile, ids, historical, stack)
            from . import gaming_arcade_cache as arcade
            try:
                arcade.historical_clear(controller)
                from . import gaming_squashfs_runtime as squash
                squash.historical_clear(controller, ids[1], stack)
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise Denied("TECHNICAL_RESOURCES_UNVERIFIED") from error
            try:
                if not controller.projector.absent(ids[1]):
                    raise Denied("PROJECTION_UNVERIFIED")
            except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError) as error:
                raise Denied("PROJECTION_UNVERIFIED") from error

            # Re-observe the external proof before certifying absence. Hold
            # the nonblocking runtime and pin locks during both observations.
            if prove_idle(controller) != kodi:
                raise Denied("RECOVERY_UNVERIFIED")
            runtime_clear(controller)
            try:
                technical()
                arcade.historical_clear(controller)
                if not squash.kernel_identity_absent(ids[1]):
                    raise Denied("PROJECTION_UNVERIFIED")
            except BlockingIOError:
                raise
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise Denied("TECHNICAL_RESOURCES_UNVERIFIED") from error
            try:
                editorial()
            except BlockingIOError:
                raise
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise Denied("EDITORIAL_PINS_UNVERIFIED") from error
            if gaming.BOOT.read_text().strip() != controller.boot:
                raise Denied("BOOT_MISMATCH")
            return {"result": "RECOVERED", "boot": controller.boot,
                    "historical_boot": historical, "session": ids[0], "reservation": ids[1],
                    "mode": "NORMAL", "resources": dict.fromkeys(RESOURCES, "ABSENT")}
