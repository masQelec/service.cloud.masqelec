"""Negotiated download admission within a confirmed GAMING session."""
import fcntl
import subprocess
import uuid

from . import gaming, gaming_mixed, quiesce as q

CAPABILITY = "navigation-admission/1"
FIELDS = {
    "navigation-enter": {"boot", "session", "frontend_ready"},
    "navigation-status": {"boot", "session"},
    "launch-pause": {"boot", "session", "token", "writer_quiescent"},
    "navigation-return": {"boot", "session", "token", "frontend_ready"},
}


class Navigation:
    def __init__(self, root, *, boot=gaming.BOOT, game_probe=gaming_mixed.game_unit, enabled=lambda: True):
        self.root, self.boot, self.game_probe = root, boot, game_probe
        self.enabled = enabled
        # Restart never implicitly restores browsing authorization.
        self.armed = None

    def ticket(self):
        ticket = q.download_ticket(self.root)
        if ticket is not None and ticket == self.armed and ticket[0] == self.boot.read_text().strip():
            return ticket
        return None

    def permitted(self):
        return (not q.closed(self.root) and q.read_state(self.root, gaming.MIXED_GAME) is None
                or self.ticket() is not None)

    def verify_session(self, req):
        from .gaming_download import check
        current = q.read_state(self.root, gaming.SESSION)
        check(gaming.uuid_text(req["boot"]) and gaming.uuid_text(req["session"]))
        check(req["boot"] == self.boot.read_text().strip(), "BOOT_MISMATCH")
        check(current is not None and current.get("boot_id") == req["boot"]
              and current.get("id") == req["session"] and current.get("mode") == "GAMING"
              and current.get("source") in gaming.SOURCES and current.get("kodi_invocation")
              and q._token(self.root) is None
              and q.read_state(self.root, "retired-" + req["session"]) is None,
              "SESSION_UNVERIFIED")
        record = q.read_state(self.root, q.DOWNLOAD_NAVIGATION)
        if record and (record.get("boot"), record.get("session")) != (req["boot"], req["session"]):
            record = None
        return record

    def proof(self):
        from .gaming_download import check
        try:
            exited = self.game_probe()[0] == "EXITED"
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            exited = False
        check(exited, "GAME_EXIT_UNVERIFIED")

    def reply(self, ctl, rec):
        from .gaming_download import response
        active = ctl.ledger.active()
        quiet = ctl.idle() and q.drained(self.root)
        return response("OK", extension=CAPABILITY,
                        boot=rec["boot"], session=rec["session"], token=rec["token"],
                        phase=rec["phase"], source_quiescent=quiet,
                        transfer_id=active["id"] if active is not None else None,
                        transfer_epoch=active["epoch"] if active is not None else None,
                        transfer_state=active["state"] if active is not None else None,
                        navigation_authorized=self.ticket() is not None)

    def handle(self, ctl, op, req):
        from .gaming_download import check, ID
        # Controller lock is held by caller. Never hold it waiting for a child.
        check(not ctl.closing, "SOURCE_UNVERIFIED")
        with q._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, self.root):
            rec = self.verify_session(req)
            if op == "navigation-status":
                check(rec is not None, "NAVIGATION_UNREGISTERED")
                return self.reply(ctl, rec)
            if op in ("navigation-enter", "navigation-return"):
                check(self.enabled(), "SOURCE_UNVERIFIED")
                check(req["frontend_ready"] is True, "FRONTEND_UNVERIFIED")
                check(q.read_state(self.root, gaming.MIXED_GAME) is None, "GAME_RESERVATION_ACTIVE")
                if op == "navigation-enter":
                    check(rec is None or rec.get("phase") == "BROWSING", "LAUNCH_FENCE_ACTIVE")
                    # An idempotent retry during a live browse read does not
                    # re-arm anything or change the ticket.
                    if rec and self.ticket() is not None:
                        return self.reply(ctl, rec)
                else:
                    check(rec is not None and req["token"] == rec.get("token")
                          and rec.get("phase") in ("PAUSING", "LAUNCH_READY"), "STALE_NAVIGATION")
                check(ctl.idle() and q.drained(self.root), "SOURCE_UNVERIFIED")
                active = ctl.ledger.active()
                check(active is None or active["state"] == "PAUSED", "RECONCILE_REQUIRED")
                self.proof()
                # New token on entry/re-arm/return fences all old launch messages.
                rec = {"boot": req["boot"], "session": req["session"],
                       "token": uuid.uuid4().hex, "phase": "BROWSING"}
                q.write_state(self.root, q.DOWNLOAD_NAVIGATION, rec)
                self.armed = (rec["boot"], rec["session"], rec["token"])
                return self.reply(ctl, rec)
            check(rec is not None and isinstance(req["token"], str)
                  and ID.fullmatch(req["token"]) and req["token"] == rec.get("token"),
                  "STALE_NAVIGATION")
            check(type(req["writer_quiescent"]) is bool)
            check(rec.get("phase") in ("BROWSING", "PAUSING", "LAUNCH_READY"), "STATE_UNCERTAIN")
            if rec["phase"] == "LAUNCH_READY":
                return self.reply(ctl, rec)
            # Fence before stopping the source. Persist even if the caller or
            # daemon dies mid-pause. No lingering ticket can grant a new lease.
            rec = {**rec, "phase": "PAUSING"}
            q.write_state(self.root, q.DOWNLOAD_NAVIGATION, rec)
            self.armed = None
            active = ctl.ledger.active()
            if active is not None:
                if active["state"] not in ("PAUSED", "PAUSING", "CANCELLING"):
                    active = ctl.ledger.state(active, "PAUSING", fence=True)
                active = ctl.settle(active)
            ctl.stop_source()
            if (req["writer_quiescent"] and ctl.idle() and q.drained(self.root)
                    and (active is None or active["state"] in ("PAUSED", "CANCELLED"))):
                rec["phase"] = "LAUNCH_READY"
                q.write_state(self.root, q.DOWNLOAD_NAVIGATION, rec)
            return self.reply(ctl, rec)
