"""Existing catalogue workers driven by the native Cloud scheduler."""
from . import quiesce


class CatalogMaintenance:
    def __init__(self, profile, stopping, log=print):
        self.profile = profile
        self.stopping = stopping
        self.log = log

    def tick(self, schedule, *, offline):
        if offline or self.stopping() or quiesce.closed():
            return

        from . import gaming_editorial, gaming_mixed, gaming_navigation, storage_retry

        role = gaming_editorial.role()
        if role not in ("MASTER", "CLIENT"):
            return

        def stopping():
            return self.stopping() or quiesce.closed()

        try:
            gaming_mixed.refresh(schedule, stopping=stopping,
                                 link_available=storage_retry.link_available, role=role)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError) as error:
            self.log("Cloud: catálogo mixto aplazado: " + type(error).__name__)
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
