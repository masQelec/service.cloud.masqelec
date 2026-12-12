"""Filesystem operations for a journaled legacy normalization.

Requires exclusive lifecycle ownership and verified stopped writers.
Does not start or stop services or make remote requests.
"""
import os
import shutil
import stat
import tempfile

from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_startup_stage as stage
from lib import rclone_two_mount_atomic_install as atomic
from lib import rclone_two_mount_legacy_finalize as finalize
from lib import rclone_two_mount_recovery_units as recovery_units
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_token_policy as policy
from lib import rclone_conf_merge as conf


def private_read(path):
    info = os.lstat(path)

    if (
        info.st_uid != os.geteuid()
        or not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise ValueError("UNSAFE_PRIVATE_FILE")

    return stage._read_file(
        path, confidential=True
    )


class NormalizationFiles:

    def __init__(
        self, folder, canonical, unit_dir,
        overrides, writers_frozen
    ):
        self.folder = folder
        self.canonical = canonical
        self.unit_dir = unit_dir
        self.overrides = dict(overrides)
        self.writers_frozen = writers_frozen

        self.recovery = os.path.join(
            folder, "canonical-recovery-candidate.conf"
        )

        self.intent = os.path.join(
            folder, "normalization-files"
        )

        journal._private_dir(folder)

        if set(self.overrides) != set(
            rollout.LEGACY_SERVICES
        ):
            raise ValueError("INCOMPLETE_OVERRIDE_INVENTORY")

    def require_frozen(self):
        if self.writers_frozen() is not True:
            raise ValueError("WRITERS_NOT_FROZEN")

    def load_intent(self):
        journal._private_dir(self.intent)

        if set(os.listdir(self.intent)) != {
            "before.conf", "after.conf"
        }:
            raise ValueError("INVALID_COMMIT_INTENT")

        before = private_read(os.path.join(
            self.intent, "before.conf"
        ))[0]

        after = private_read(os.path.join(
            self.intent, "after.conf"
        ))[0]

        recovery = private_read(self.recovery)[0]

        if finalize.merge_verified(
            before, recovery
        ) != after:
            raise ValueError("COMMIT_INTENT_CHANGED")

        return before, after

    def prepare_intent(self):
        self.require_frozen()

        if os.path.lexists(self.intent):
            return self.load_intent()

        before = private_read(self.canonical)[0]
        recovery = private_read(self.recovery)[0]

        after = finalize.merge_verified(
            before, recovery
        )

        temp = tempfile.mkdtemp(
            prefix=".normalization-files-",
            dir=self.folder
        )

        try:
            journal._write_new(
                os.path.join(temp, "before.conf"),
                before
            )

            journal._write_new(
                os.path.join(temp, "after.conf"),
                after
            )

            journal._sync(temp)

            self.require_frozen()

            if private_read(
                self.canonical
            )[0] != before:
                raise ValueError("CANONICAL_CHANGED")

            if private_read(
                self.recovery
            )[0] != recovery:
                raise ValueError("RECOVERY_CHANGED")

            if os.path.lexists(self.intent):
                raise ValueError("CONCURRENT_INTENT")

            os.rename(temp, self.intent)

            temp = None

            journal._sync(self.folder)

        finally:
            if temp is not None:
                shutil.rmtree(temp)

        return self.load_intent()

    def commit_canonical(self):
        self.require_frozen()

        before, after = self.prepare_intent()

        current, generation = private_read(
            self.canonical
        )

        # A previous invocation may have committed the file
        # before the process was interrupted.
        if current == after:
            return self.verify_commit()

        if current != before:
            raise ValueError("CANONICAL_DIVERGED")

        self.require_frozen()

        if private_read(self.canonical) != (
            current, generation
        ):
            raise ValueError("CANONICAL_CHANGED")

        journal._replace_private(
            self.canonical, after
        )

        return self.verify_commit()

    def verify_commit(self):
        self.require_frozen()

        _, after = self.load_intent()

        return private_read(
            self.canonical
        )[0] == after

    def _override_dirs(self):
        return {
            unit: os.path.join(
                self.unit_dir, unit + ".d"
            )
            for unit in rollout.LEGACY_SERVICES
        }

    def remove_owned_overrides(self):
        self.require_frozen()

        if not self.verify_commit():
            raise ValueError("CANONICAL_UNVERIFIED")

        folders = self._override_dirs()

        # Verify the complete inventory before removing anything.
        for unit, folder in folders.items():

            if not os.path.lexists(folder):
                continue

            journal._private_dir(folder)

            names = set(os.listdir(folder))

            if not names <= {
                recovery_units.DROPIN
            }:
                raise ValueError("FOREIGN_OVERRIDE")

            if names:
                path = os.path.join(
                    folder, recovery_units.DROPIN
                )

                info = os.lstat(path)

                if (
                    info.st_uid != os.geteuid()
                    or not stat.S_ISREG(info.st_mode)
                    or stat.S_IMODE(
                        info.st_mode
                    ) != 0o644
                    or stage._read_file(path)[0]
                        != self.overrides[unit]
                ):
                    raise ValueError("OVERRIDE_CHANGED")

        for unit, folder in folders.items():

            if not os.path.lexists(folder):
                continue

            self.require_frozen()

            path = os.path.join(
                folder, recovery_units.DROPIN
            )

            if os.path.lexists(path):
                atomic.remove_if_identical(
                    path, self.overrides[unit]
                )

            os.rmdir(folder)

            journal._sync(self.unit_dir)

        return self.canonical_only()

    def canonical_only(
        self, *, allow_token_refresh=False
    ):

        if any(
            os.path.lexists(folder)
            for folder in self._override_dirs().values()
        ):
            return False

        _, after = self.load_intent()

        current = private_read(self.canonical)[0]

        policy.validate_master_layout(current)

        # Exact content is mandatory by default.
        # The coordinator may permit token changes only
        # after durable start authorization. The live
        # adapter remains responsible for writer ownership.
        if allow_token_refresh is not True:
            return current == after

        return conf.same_non_token_settings(
            after, current
        )
