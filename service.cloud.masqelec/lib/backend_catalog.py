"""Existing catalogue workers driven by the native Cloud scheduler."""
import time

from . import quiesce


class CatalogMaintenance:
    def __init__(self, profile, stopping, log=print):
        self.profile = profile
        self.stopping = stopping
        self.log = log
        self._next_pin_reconcile = 0.0

    def recover_media_pins(self):
        from . import gaming_navigation

        directory = self.profile / gaming_navigation.DIRECTORY

        if not directory.exists():
            return

        pending = (directory / "view-pending.json").exists()
        if not pending and time.monotonic() < self._next_pin_reconcile:
            return

        try:
            store = gaming_navigation.Store(self.profile)

            if pending:
                store.recover_activation()

            if time.monotonic() < self._next_pin_reconcile:
                return

            retired = store.media_pins().reconcile()
            self._next_pin_reconcile = time.monotonic() + 60

            if retired:
                self.log(
                    "Cloud: pins editoriales recuperados: "
                    + str(retired)
                )

        except BlockingIOError:
            return

        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
            self.log(
                "Cloud: recuperación editorial aplazada: "
                + type(error).__name__
            )

    def tick(self, schedule, *, offline):
        if not self.stopping():
            self.recover_media_pins()
        if offline or self.stopping() or quiesce.closed(quiesce.ROOT):
            return

        from . import gaming_editorial, gaming_navigation, storage_retry

        role = gaming_editorial.role()
        if role not in ("MASTER", "CLIENT"):
            return

        def stopping():
            return self.stopping() or quiesce.closed(quiesce.ROOT)

        if stopping():
            return
        try:
            gaming_navigation.tick(schedule, role, self.profile,
                                   storage_retry.link_available(), stopping)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError) as error:
            self.log("Cloud: navegación Gaming aplazada: " + type(error).__name__)
        if not stopping():
            from . import gaming_direct_policy
            try:
                gaming_direct_policy.sync(schedule, self.profile, stopping)
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError) as error:
                self.log("Cloud: dependencias Gaming aplazadas: " + type(error).__name__)

        if not stopping():
            from . import gaming_native_catalog
            try:
                gaming_native_catalog.tick(schedule, self.profile, stopping,
                                           storage_retry.link_available())
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError) as error:
                self.log("Cloud: catálogo nativo aplazado: " + type(error).__name__)
