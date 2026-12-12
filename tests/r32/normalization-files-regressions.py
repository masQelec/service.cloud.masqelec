import os
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from lib import rclone_two_mount_normalization_files as files
from lib import rclone_two_mount_legacy_finalize as finalize
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_recovery_units as recovery_units
from lib import rclone_token_policy as policy


class PowerLoss(BaseException):
    pass


def fixture(onedrive="local", google="local"):
    rows = []

    for name, kind, value in (
        ("one1", "onedrive", onedrive),
        ("one2", "onedrive", onedrive),
        ("google1", "drive", google),
        ("google2", "drive", google)
    ):
        rows.extend([
            "[" + name + "]",
            "type = " + kind
        ])

        if kind == "onedrive":
            rows.extend([
                "drive_id = " + name,
                "drive_type = personal"
            ])

        rows.extend([
            "token = " + json.dumps({
                "refresh_token": value + "-" + name,
                "access_token": "synthetic"
            }),
            ""
        ])

    return "\n".join(rows).encode()


class Environment:

    def __init__(self, root):
        self.root = root
        self.folder = root / "transaction"
        self.units = root / "units"
        self.canonical = root / "rclone.conf"

        self.folder.mkdir(mode=0o700)
        self.units.mkdir(mode=0o700)

        self.recovery = self.folder / (
            "canonical-recovery-candidate.conf"
        )

        self.original = fixture()
        self.recovered = fixture("rotated", "older")

        self.expected = finalize.merge_verified(
            self.original, self.recovered
        )

        journal._write_new(
            str(self.canonical), self.original
        )

        journal._write_new(
            str(self.recovery), self.recovered
        )

        self.overrides = {}

        for unit in rollout.LEGACY_SERVICES:

            directory = self.units / (unit + ".d")
            directory.mkdir(mode=0o700)

            path = directory / recovery_units.DROPIN

            data = ("synthetic " + unit).encode()

            path.write_bytes(data)
            path.chmod(0o644)

            self.overrides[unit] = data

        self.frozen = True

    def adapter(self):
        return files.NormalizationFiles(
            str(self.folder),
            str(self.canonical),
            str(self.units),
            self.overrides,
            lambda: self.frozen
        )


def exercise(name, scenario):

    with tempfile.TemporaryDirectory(
        prefix="normalization-files-"
    ) as folder:

        scenario(Environment(Path(folder)))

    print("FILESYSTEM", name, "PASS")


def blocked(fn):

    try:
        fn()
    except (ValueError, OSError):
        return

    raise AssertionError("Unexpected permission")


def normal(e):
    a = e.adapter()

    assert a.commit_canonical()
    assert a.verify_commit()

    assert e.canonical.read_bytes() == e.expected

    assert a.remove_owned_overrides()
    assert a.canonical_only()

    assert not list(e.units.iterdir())

    # Recovery source and durable backups are preserved.
    assert e.recovery.read_bytes() == e.recovered

    assert (
        e.folder / "normalization-files/before.conf"
    ).read_bytes() == e.original

    for p in (
        e.canonical,
        e.recovery,
        e.folder / "normalization-files/before.conf",
        e.folder / "normalization-files/after.conf"
    ):
        assert p.stat().st_mode & 0o777 == 0o600

    assert a.commit_canonical()
    assert a.remove_owned_overrides()


def interrupted_after_commit(e):

    real = journal._replace_private

    def interrupt(path, content):
        real(path, content)
        raise PowerLoss()

    with patch.object(
        journal, "_replace_private",
        side_effect=interrupt
    ):
        try:
            e.adapter().commit_canonical()
        except PowerLoss:
            pass
        else:
            raise AssertionError("Missing interruption")

    assert e.canonical.read_bytes() == e.expected

    # Recreate adapter: persistent state only.
    a = e.adapter()

    assert a.commit_canonical()
    assert a.remove_owned_overrides()


def interrupted_after_unlink(e):

    a = e.adapter()

    assert a.commit_canonical()

    real = files.atomic.remove_if_identical

    def interrupt(path, content):
        real(path, content)
        raise PowerLoss()

    with patch.object(
        files.atomic, "remove_if_identical",
        side_effect=interrupt
    ):
        try:
            a.remove_owned_overrides()
        except PowerLoss:
            pass
        else:
            raise AssertionError("Missing interruption")

    a = e.adapter()

    assert a.verify_commit()
    assert a.remove_owned_overrides()
    assert not list(e.units.iterdir())


def writer_active(e):

    e.frozen = False

    blocked(e.adapter().commit_canonical)

    assert e.canonical.read_bytes() == e.original

    assert not (
        e.folder / "normalization-files"
    ).exists()


def foreign_override(e):

    a = e.adapter()

    assert a.commit_canonical()

    unit = rollout.LEGACY_SERVICES[-1]

    extra = e.units / (
        unit + ".d"
    ) / "custom.conf"

    extra.write_text("foreign")

    blocked(a.remove_owned_overrides)

    assert extra.exists()

    for unit in rollout.LEGACY_SERVICES:
        assert (
            e.units / (unit + ".d") /
            recovery_units.DROPIN
        ).exists()


def changed_override(e):

    a = e.adapter()

    assert a.commit_canonical()

    unit = rollout.LEGACY_SERVICES[-1]

    path = (
        e.units / (unit + ".d") /
        recovery_units.DROPIN
    )

    path.write_bytes(b"modified")

    blocked(a.remove_owned_overrides)

    assert path.read_bytes() == b"modified"

    assert len(list(e.units.iterdir())) == 4


def changed_canonical(e):

    a = e.adapter()

    a.prepare_intent()

    external = fixture("external", "new-google")

    journal._replace_private(
        str(e.canonical), external
    )

    blocked(a.commit_canonical)

    assert e.canonical.read_bytes() == external


def unsafe_permissions(e):

    e.canonical.chmod(0o644)

    blocked(e.adapter().commit_canonical)

    assert e.canonical.read_bytes() == e.original


def legitimate_refresh_after_start(e):

    a = e.adapter()

    assert a.commit_canonical()
    assert a.remove_owned_overrides()

    refreshed = fixture("refreshed", "local")

    journal._replace_private(
        str(e.canonical), refreshed
    )

    e.frozen = False

    assert not a.canonical_only()

    assert a.canonical_only(
        allow_token_refresh=True
    )

    assert e.canonical.read_bytes() == refreshed

    blocked(a.commit_canonical)



def changed_after_override_removal(e):

    a = e.adapter()

    assert a.commit_canonical()
    assert a.remove_owned_overrides()

    external = fixture("external", "local")

    journal._replace_private(
        str(e.canonical), external
    )

    # No writer was authorized yet.
    assert e.frozen
    assert not a.verify_commit()
    assert not a.canonical_only()
    assert e.canonical.read_bytes() == external


def changed_identity_after_start(e):

    a = e.adapter()

    assert a.commit_canonical()
    assert a.remove_owned_overrides()

    changed = fixture(
        "refreshed", "local"
    ).replace(
        b"drive_id = one1",
        b"drive_id = different-account"
    )

    journal._replace_private(
        str(e.canonical), changed
    )

    e.frozen = False

    assert not a.canonical_only()

    assert not a.canonical_only(
        allow_token_refresh=True
    )

    assert e.canonical.read_bytes() == changed


for scenario in (
    normal,
    interrupted_after_commit,
    interrupted_after_unlink,
    writer_active,
    foreign_override,
    changed_override,
    changed_canonical,
    unsafe_permissions,
    legitimate_refresh_after_start,
    changed_after_override_removal,
    changed_identity_after_start
):
    exercise(scenario.__name__, scenario)

print("NORMALIZATION_FILESYSTEM_REGRESSIONS=11_PASS")
print("NO_REAL_OAUTH_FILES_ACCESSED=PASS")
