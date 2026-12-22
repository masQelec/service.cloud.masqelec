"""Nonblocking admission fence for controlled backend replacement."""

from contextlib import contextmanager, ExitStack

from . import backend_owner, quiesce


@contextmanager
def admission(worker):
    """Acquire reload admission without interrupting active work."""

    from .cloud_daemon import operating_mode

    if worker.ipc is None or worker.stopping:
        yield False
        return

    if operating_mode(worker.root, worker.boot) != "NORMAL":
        yield False
        return

    for job in (worker.catalog_job, worker.slot_job):
        if job is not None and not job.done():
            yield False
            return

    if not worker.ipc.begin_reload():
        yield False
        return

    locks = ExitStack()

    try:
        try:
            locks.enter_context(
                quiesce._lock(
                    "backend-activation",
                    backend_owner.EXCLUSIVE,
                    worker.root,
                )
            )

            locks.enter_context(
                quiesce._lock(
                    "admission",
                    backend_owner.EXCLUSIVE,
                    worker.root,
                )
            )

            ready = (
                operating_mode(
                    worker.root, worker.boot
                ) == "NORMAL"
                and backend_owner.selected(
                    worker.path
                ) == backend_owner.DAEMON
                and quiesce.drained(worker.root)
                and not quiesce.has_kodi_jobs(worker.root)
            )

        except (OSError, ValueError, KeyError):
            ready = False

        if not ready:
            locks.close()
            worker.ipc.cancel_reload()

        yield ready

    finally:
        locks.close()
        worker.ipc.cancel_reload()
