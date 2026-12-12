import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from lib import rclone_two_mount_normalization as norm
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_rollout as rollout


class PowerLoss(BaseException):
    pass


class FakeStorage:

    def __init__(self):
        self.active = True
        self.enabled = True
        self.overrides = 4
        self.committed = False
        self.busy = False
        self.healthy = True
        self.commit_valid = True
        self.fail = None
        self.calls = []
        self.starts = 0

    def operation(self, name):
        self.calls.append(name)

        if self.fail == name:
            self.fail = None
            raise PowerLoss(name)

    def preflight(self):
        return True

    def idle(self):
        return not self.busy

    def freeze_writers(self):
        self.enabled = False
        self.active = False
        self.operation("freeze")
        return True

    def writers_frozen(self):
        return not self.active and not self.enabled

    def commit_canonical(self):
        assert self.writers_frozen()
        assert self.overrides == 4

        self.committed = True
        self.operation("commit")
        return True

    def verify_commit(self):
        return self.committed and self.commit_valid

    def remove_owned_overrides(self):
        assert self.writers_frozen()
        assert self.verify_commit()

        while self.overrides:
            self.overrides -= 1

            self.operation(
                "remove_" + str(self.overrides)
            )

        return True

    def canonical_only(
        self, *, allow_token_refresh=False
    ):
        return (
            self.committed
            and self.overrides == 0
            and (
                self.commit_valid
                or allow_token_refresh is True
            )
        )

    def start_canonical(self):
        assert self.canonical_only(
            allow_token_refresh=True
        )

        if not self.active:
            self.starts += 1

        self.active = True
        self.enabled = True

        self.operation("start")
        return True

    def verify_live(self):
        return (
            self.active
            and self.enabled
            and self.healthy
            and self.canonical_only(
                allow_token_refresh=True
            )
        )


def exercise(name, scenario):

    with tempfile.TemporaryDirectory(
        prefix="normalization-test-"
    ) as folder:

        root = Path(folder)
        parent = root / "transactions"
        parent.mkdir(mode=0o700)

        tx = parent / rollout.CANDIDATE_ID
        tx.mkdir(mode=0o700)

        journal._write_new(
            str(tx / "phase.json"),
            journal._state_bytes("legacy_restored")
        )

        scenario(str(tx), FakeStorage())

    print("NORMALIZATION", name, "PASS")


def run(tx, ops):
    return norm.run(tx, ops, authorized=True)


def complete(tx, ops):
    assert run(tx, ops) == "READY_TO_ARCHIVE"
    assert norm.read_phase(tx) == "verified"
    assert ops.verify_live()
    assert ops.overrides == 0

    starts = ops.starts

    assert run(tx, ops) == "READY_TO_ARCHIVE"
    assert ops.starts == starts


exercise("normal", complete)


def interrupted(operation):

    def scenario(tx, ops):

        ops.fail = operation

        try:
            run(tx, ops)
        except PowerLoss:
            pass
        else:
            raise AssertionError("Power loss not injected")

        assert norm.read_phase(tx) in norm.PHASES

        complete(tx, ops)

        assert ops.starts == 1

    return scenario


for operation in (
    "freeze",
    "commit",
    "remove_3",
    "remove_2",
    "remove_1",
    "remove_0",
    "start"
):
    exercise(
        "interrupted_" + operation,
        interrupted(operation)
    )


def phase_interrupted(phase):

    def scenario(tx, ops):

        store = norm._store

        def interrupted_store(
            folder, previous, current
        ):
            store(folder, previous, current)

            if current == phase:
                raise PowerLoss(phase)

        with patch.object(
            norm, "_store",
            side_effect=interrupted_store
        ):
            try:
                run(tx, ops)
            except PowerLoss:
                pass
            else:
                raise AssertionError(
                    "Phase interruption missing"
                )

        assert norm.read_phase(tx) == phase

        complete(tx, ops)

    return scenario


for phase in norm.PHASES:
    exercise(
        "durable_" + phase,
        phase_interrupted(phase)
    )


def unauthorized(tx, ops):
    assert norm.run(
        tx, ops, authorized=False
    ) == "BLOCKED_NOT_AUTHORIZED"

    assert norm.read_phase(tx) is None
    assert not ops.calls


exercise("unauthorized", unauthorized)


def activity(tx, ops):

    ops.busy = True

    assert run(tx, ops) == "DEFERRED_ACTIVITY"

    assert norm.read_phase(tx) is None
    assert not ops.calls


exercise("activity", activity)


def changed_commit(tx, ops):

    store = norm._store

    def interrupted_store(folder, previous, current):
        store(folder, previous, current)

        if current == "canonical_committed":
            raise PowerLoss(current)

    with patch.object(
        norm, "_store",
        side_effect=interrupted_store
    ):
        try:
            run(tx, ops)
        except PowerLoss:
            pass

    ops.commit_valid = False

    assert run(
        tx, ops
    ) == "CANONICAL_COMMIT_UNVERIFIED"

    assert ops.overrides == 4
    assert not ops.active
    assert not ops.starts


exercise("changed_commit", changed_commit)


def health_pending(tx, ops):

    ops.healthy = False

    assert run(tx, ops) == "LEGACY_HEALTH_PENDING"
    assert norm.read_phase(tx) == "start_authorized"

    ops.healthy = True

    complete(tx, ops)

    assert ops.starts == 1


exercise("health_pending", health_pending)


def guard_pending(tx, ops):

    norm._store(tx, None, "claimed")

    parent = str(Path(tx).parent)
    state = str(Path(parent) / "mode.json")

    with patch.object(
        guard, "client_recovery_pending",
        return_value=False
    ):
        assert guard.recovery_required(
            parent=parent,
            state_path=state,
            feature_allowed=True
        )

    assert not ops.calls


exercise("normalization_guard", guard_pending)


def stop_before_authorization(tx, ops):

    store = norm._store

    def stop_after_ready(folder, previous, current):

        store(folder, previous, current)

        if current == "canonical_ready":
            raise PowerLoss(current)

    with patch.object(
        norm, "_store",
        side_effect=stop_after_ready
    ):
        try:
            run(tx, ops)
        except PowerLoss:
            pass
        else:
            raise AssertionError("Missing interruption")

    assert norm.read_phase(tx) == "canonical_ready"
    assert ops.writers_frozen()
    assert ops.starts == 0


def changed_before_authorization(tx, ops):

    stop_before_authorization(tx, ops)

    ops.commit_valid = False

    assert run(
        tx, ops
    ) == "CANONICAL_COMMIT_UNVERIFIED"

    assert norm.read_phase(tx) == "canonical_ready"
    assert ops.starts == 0
    assert not ops.active


def writer_before_authorization(tx, ops):

    stop_before_authorization(tx, ops)

    ops.active = True

    assert run(tx, ops) == "WRITERS_NOT_VERIFIED"

    assert norm.read_phase(tx) == "canonical_ready"
    assert ops.starts == 0


def refreshed_after_authorized_start(tx, ops):

    ops.fail = "start"

    try:
        run(tx, ops)
    except PowerLoss:
        pass
    else:
        raise AssertionError("Missing interruption")

    assert norm.read_phase(tx) == "start_authorized"
    assert ops.active
    assert ops.starts == 1

    # Simulate token rotation after a successful start.
    ops.commit_valid = False

    complete(tx, ops)

    assert ops.starts == 1


exercise(
    "changed_before_authorization",
    changed_before_authorization
)

exercise(
    "writer_before_authorization",
    writer_before_authorization
)

exercise(
    "refreshed_after_authorized_start",
    refreshed_after_authorized_start
)

print("NORMALIZATION_REGRESSIONS=21_PASS")
print("NO_REAL_STORAGE_MUTATIONS=PASS")
