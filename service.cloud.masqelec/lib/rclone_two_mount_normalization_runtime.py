"""Experimental normalization composition.

No automatic production entry point.
All external writer and service guarantees must be supplied
by an explicitly authorized lifecycle owner.
"""

import os
import uuid

from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_recovery_units as recovery
from lib import rclone_two_mount_normalization as norm
from lib import rclone_two_mount_normalization_files as files
from lib import rclone_two_mount_normalization_systemd as systemd
from lib import rclone_two_mount_legacy_finalize as finalize
from lib import rclone_two_mount_startup_stage as stage
from lib import rclone_conf_merge as conf


class Operations:

    def __init__(
        self, folder, canonical, unit_dir,
        *, exclusive, idle, writers_allowed,
        mounts_clear, layout_verified, live_health,
        invoke
    ):
        self.folder = folder
        self.canonical = canonical
        self.unit_dir = unit_dir
        self.exclusive = exclusive
        self.idle_callback = idle

        self.saved = {
            unit: files.private_read(
                os.path.join(folder, unit)
            )[0]
            for unit in rollout.LEGACY_SERVICES
        }

        self.recovery_path = os.path.join(
            folder, "canonical-recovery-candidate.conf"
        )

        self.expected = recovery.overrides(
            self.saved, self.recovery_path
        )

        self.controller = systemd.NormalizationSystemd(
            enabled=True,
            exclusive=self.owned,
            writers_allowed=writers_allowed,
            mounts_clear=mounts_clear,
            start_authorized=self.start_authorized,
            canonical_safe=lambda: self.canonical_only(
                allow_token_refresh=True
            ),
            layout_verified=layout_verified,
            live_health=live_health,
            invoke=invoke,
        )

        self.storage = files.NormalizationFiles(
            folder, canonical, unit_dir,
            self.expected,
            self.controller.writers_frozen
        )

    def units_unchanged(self):
        for unit, expected in self.saved.items():
            path = os.path.join(self.unit_dir, unit)

            if not guard._safe_file(path, 0o644):
                return False

            if stage._read_file(path)[0] != expected:
                return False

        return True

    def owned(self):
        return (
            self.exclusive() is True
            and self.units_unchanged()
        )

    def idle(self):
        return self.owned() and self.idle_callback() is True

    def preflight(self):
        if not self.owned():
            return False

        if not guard._legacy_recovery_complete(
            self.folder, self.unit_dir
        ):
            return False

        for unit in self.saved:
            folder = os.path.join(
                self.unit_dir, unit + ".d"
            )

            if set(os.listdir(folder)) != {
                recovery.DROPIN
            }:
                return False

        baseline = files.private_read(
            os.path.join(self.folder, "canonical.conf")
        )[0]

        current = files.private_read(
            self.canonical
        )[0]

        candidate = files.private_read(
            self.recovery_path
        )[0]

        if not conf.same_non_token_settings(
            baseline, current
        ):
            return False

        finalize.merge_verified(current, candidate)

        return True

    def start_authorized(self):
        return (
            self.owned()
            and norm.read_phase(self.folder)
            in ("start_authorized", "verified")
        )

    def freeze_writers(self):
        return self.controller.freeze_writers()

    def writers_frozen(self):
        return self.controller.writers_frozen()

    def commit_canonical(self):
        return self.storage.commit_canonical()

    def verify_commit(self):
        return self.storage.verify_commit()

    def remove_owned_overrides(self):
        return self.storage.remove_owned_overrides()

    def canonical_only(self, *, allow_token_refresh=False):
        if not self.owned():
            return False

        if allow_token_refresh is True:
            if not self.start_authorized():
                return False

        return self.storage.canonical_only(
            allow_token_refresh=allow_token_refresh
        )

    def start_canonical(self):
        return self.controller.start_canonical()

    def verify_live(self):
        return self.controller.verify_live()

def _archive_pending(parent):
    return os.path.join(
        parent, guard.ARCHIVE_PENDING
    )


def _read_archive_pending(parent):
    import json
    import re

    path = _archive_pending(parent)

    if not os.path.lexists(path):
        return None

    raw = files.private_read(path)[0]

    if len(raw) > 4096:
        raise ValueError("ARCHIVE_RECEIPT_TOO_LARGE")

    record = json.loads(raw)

    if (
        not isinstance(record, dict)
        or set(record) != {"schema", "destination"}
        or type(record["schema"]) is not int
        or record["schema"] != 1
        or not isinstance(record["destination"], str)
        or not re.fullmatch(
            r"legacy-normalized-[0-9a-f]{32}",
            record["destination"]
        )
    ):
        raise ValueError("INVALID_ARCHIVE_RECEIPT")

    return os.path.join(
        parent, record["destination"]
    )


def _prepare_archive(parent):
    import json
    import uuid

    destination = _read_archive_pending(parent)

    if destination is None:
        name = "legacy-normalized-" + uuid.uuid4().hex

        destination = os.path.join(parent, name)

        if os.path.lexists(destination):
            raise ValueError("ARCHIVE_DESTINATION_CONFLICT")

        record = {
            "schema": 1,
            "destination": name,
        }

        data = json.dumps(record, sort_keys=True).encode("utf-8") + bytes([10])

        journal._write_new(
            _archive_pending(parent), data
        )

    # The receipt must be durable before rename.
    journal._sync(parent)

    return destination


def _finish_archive(parent, destination, exclusive):
    journal._private_dir(parent)
    journal._private_dir(destination)

    if exclusive() is not True:
        return "BLOCKED_ARCHIVE_OWNERSHIP"

    source = os.path.join(
        parent, rollout.CANDIDATE_ID
    )

    if os.path.lexists(source):
        return "BLOCKED_ARCHIVE_CONFLICT"

    if _read_archive_pending(parent) != destination:
        return "BLOCKED_ARCHIVE_CONFLICT"

    if (
        journal.phase(destination) != "legacy_restored"
        or norm.read_phase(destination) != "verified"
    ):
        return "BLOCKED_ARCHIVE_PHASE"

    # Confirm the renamed journal before unblocking
    # ordinary storage maintenance.
    journal._sync(destination)
    journal._sync(parent)

    if exclusive() is not True:
        return "BLOCKED_ARCHIVE_OWNERSHIP"

    os.unlink(_archive_pending(parent))
    journal._sync(parent)

    return "NORMALIZATION_ARCHIVED"


def _archive_verified(parent, folder, ops):
    journal._private_dir(parent)
    journal._private_dir(folder)

    if not ops.owned():
        return "BLOCKED_ARCHIVE_OWNERSHIP"

    if (
        journal.phase(folder) != "legacy_restored"
        or norm.read_phase(folder) != "verified"
    ):
        return "BLOCKED_ARCHIVE_PHASE"

    if ops.canonical_only(
        allow_token_refresh=True
    ) is not True:
        return "BLOCKED_ARCHIVE_LAYOUT"

    if ops.verify_live() is not True:
        return "BLOCKED_ARCHIVE_HEALTH"

    journal._sync(folder)

    if not ops.owned():
        return "BLOCKED_ARCHIVE_OWNERSHIP"

    if ops.canonical_only(
        allow_token_refresh=True
    ) is not True:
        return "BLOCKED_ARCHIVE_LAYOUT"

    destination = _prepare_archive(parent)

    if os.path.lexists(destination):
        return "BLOCKED_ARCHIVE_CONFLICT"

    if not ops.owned():
        return "BLOCKED_ARCHIVE_OWNERSHIP"

    os.rename(folder, destination)

    return _finish_archive(
        parent, destination, ops.exclusive
    )


def execute(
    parent, canonical, unit_dir, state_path,
    *, authorized=False,
    fence_owned=None, idle=None,
    writers_allowed=None, mounts_clear=None,
    layout_verified=None, live_health=None,
    client_pending=None, invoke=None,
    archive_verified=False
):
    """Execute under exclusive migration journal ownership."""

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    callbacks = (
        fence_owned, idle, writers_allowed,
        mounts_clear, layout_verified, live_health,
        client_pending, invoke
    )

    if not all(callable(fn) for fn in callbacks):
        return "BLOCKED_MISSING_RUNTIME_GUARDS"

    try:
        if fence_owned() is not True:
            return "BLOCKED_WRITER_FENCE"

        folder = os.path.join(
            parent, rollout.CANDIDATE_ID
        )

        if not os.path.lexists(parent):
            return "NO_PENDING"

        with journal.locked(parent):

            def exclusive():
                return (
                    fence_owned() is True
                    and client_pending() is False
                    and not guard.legacy_recovery_pending()
                    and not os.path.lexists(state_path)
                )

            if not exclusive():
                return "BLOCKED_RUNTIME_CONFLICT"

            pending = _read_archive_pending(parent)

            if pending is not None:

                if archive_verified is not True:
                    return "BLOCKED_ARCHIVE_PENDING"

                if not os.path.lexists(folder):

                    result = _finish_archive(
                        parent, pending, exclusive
                    )

                    if result == "NORMALIZATION_ARCHIVED":
                        return "NO_PENDING"

                    return result

                if os.path.lexists(pending):
                    return "BLOCKED_ARCHIVE_CONFLICT"

                if norm.read_phase(folder) != "verified":
                    return "BLOCKED_ARCHIVE_PHASE"

            if not os.path.lexists(folder):
                if archive_verified is True:
                    journal._sync(parent)
                return "NO_PENDING"

            if journal.phase(folder) != "legacy_restored":
                return "BLOCKED_ROLLBACK_PHASE"

            ops = Operations(
                folder, canonical, unit_dir,
                exclusive=exclusive,
                idle=idle,
                writers_allowed=writers_allowed,
                mounts_clear=mounts_clear,
                layout_verified=layout_verified,
                live_health=live_health,
                invoke=invoke
            )

            result = norm.run(
                folder, ops, authorized=True
            )

            if (
                result == "READY_TO_ARCHIVE"
                and archive_verified is True
            ):
                return _archive_verified(
                    parent, folder, ops
                )

            return result

    except BlockingIOError:
        return "BLOCKED_TRANSACTION_LOCK"

    except Exception:
        return "NORMALIZATION_RECOVERY_REQUIRED"


def execute_fenced(
    parent, canonical, unit_dir, state_path,
    *,
    authorized=False,
    fence_parent=None,
    **options
):
    """Explicit experimental entry point with a real writer lease."""

    from lib import rclone_two_mount_writer_fence as fence

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    if "fence_owned" in options:
        return "BLOCKED_EXTERNAL_FENCE_OVERRIDE"

    try:
        with fence.hold(fence_parent) as lease:

            return execute(
                parent,
                canonical,
                unit_dir,
                state_path,
                authorized=True,
                fence_owned=lease.owned,
                **options
            )

    except BlockingIOError:
        return "DEFERRED_WRITER_BUSY"

    except (OSError, ValueError):
        return "BLOCKED_WRITER_FENCE"


class NativeChecks:
    """Native validation callbacks for the normalization controller."""

    def __init__(self, folder, extra_layout_check):

        self.folder = os.fspath(folder)
        self.extra_layout_check = extra_layout_check

    def phase(self):

        marker = os.path.join(
            self.folder, "normalization.json"
        )

        if not os.path.lexists(marker):
            return None

        return norm.read_phase(self.folder)

    def commands(self, *, canonical=False):

        from lib import rclone_two_mount_native_writers as native

        units = {
            unit: files.private_read(
                os.path.join(self.folder, unit)
            )[0]
            for unit in native.LEGACY
        }

        path = None if canonical else os.path.join(
            self.folder,
            "canonical-recovery-candidate.conf"
        )

        return native.expected_commands(
            units, recovery_path=path
        )

    def writers_allowed(self, allowed):

        from lib import rclone_two_mount_native_writers as native

        try:

            phase = self.phase()

            if phase not in (
                None,
                "claimed",
                "canonical_committed",
                "canonical_ready",
                "start_authorized",
                "verified",
            ):
                return False

            canonical = phase in (
                "start_authorized", "verified"
            )

            return native.verify(
                self.commands(canonical=canonical),
                allowed
            )

        except (
            OSError, ValueError, TypeError,
            KeyError, UnicodeError,
        ):
            return False

    def layout_verified(self):

        from lib import rclone_two_mount_native_writers as native

        try:

            if self.phase() not in (
                "start_authorized", "verified"
            ):
                return False

            return (
                native.verify_effective(
                    self.commands(canonical=True)
                ) is True
                and self.extra_layout_check() is True
            )

        except (
            OSError, ValueError, TypeError,
            KeyError, UnicodeError,
        ):
            return False


def execute_native_fenced(
    parent, canonical, unit_dir, state_path,
    *,
    authorized=False,
    layout_verified=None,
    **options
):
    """Experimental entry: common fence plus native writer validation."""

    from lib import rclone_two_mount_normalization_systemd as sd

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    if (
        "writers_allowed" in options
        or "fence_owned" in options
    ):
        return "BLOCKED_EXTERNAL_GUARD_OVERRIDE"

    if not callable(layout_verified):
        return "BLOCKED_MISSING_RUNTIME_GUARDS"

    folder = os.path.join(
        parent, rollout.CANDIDATE_ID
    )

    checks = NativeChecks(folder, layout_verified)

    options.setdefault("invoke", sd.systemd_command)

    return execute_fenced(
        parent, canonical, unit_dir, state_path,
        authorized=True,
        writers_allowed=checks.writers_allowed,
        layout_verified=checks.layout_verified,
        **options
    )
