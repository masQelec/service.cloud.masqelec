"""One timer tick. Disabled until private opt-in and separate lab authorization."""
import json
import os
from pathlib import Path
import socket
import subprocess
from lib import gaming_runtime_evidence_delivery as delivery
from lib import gaming_runtime_evidence_export as ex
from lib import gaming, gaming_editorial, gaming_navigation as nav, quiesce as q


def retired_snapshot(root, boot):
    """Read-only proof: NORMAL history and retired views are not live leases."""
    if q.closed(root) or q.read_state(root, gaming.MIXED_GAME) is not None:
        raise ValueError("ACTIVE_GAME")
    session = q.read_state(root, gaming.SESSION)
    view = q.read_state(root, gaming.MIXED_VIEW)
    navigation = q.read_state(root, q.DOWNLOAD_NAVIGATION)
    pins = {}
    def retired(sid, record_boot):
        if record_boot != boot or not gaming.uuid_text(sid):
            raise ValueError("SESSION_IDENTITY")
        marker = q.read_state(root, "retired-" + sid)
        if marker not in ({"result": "RELEASED"}, {"result": "CANCELLED"}):
            raise ValueError("SESSION_NOT_RETIRED")
        pins[sid] = marker
        return marker["result"]
    if session is not None:
        if session.get("mode") != "NORMAL":
            raise ValueError("SESSION_ACTIVE")
        result = retired(session["id"], session["boot_id"])
        if result == "RELEASED" and not session.get("kodi_invocation"):
            raise ValueError("SESSION_EXIT_UNVERIFIED")
        if result == "CANCELLED" and session.get("confirmed_at") is not None:
            raise ValueError("SESSION_RETIREMENT_CONFLICT")
    for record in (view, navigation):
        if record is not None:
            retired(record["session"], record["boot"])
    return session, view, navigation, pins


def idle():
    # Use existing absence proof or a positive local Kodi response; unknown => defer.
    from lib import backend_media, tvheadend_activity as tvh, gaming_mixed
    from lib import rclone_two_mount_kodi_idle as kodi
    from lib.pvr_http import _tvh_api_get_json
    try:
        if gaming_editorial.role() != "MASTER":
            return False
        boot = gaming.BOOT.read_text().strip()
        before = retired_snapshot(q.ROOT, boot)
        if gaming_mixed.game_unit()[0] != "EXITED":
            return False
        restored = gaming.recovery_safe()
        session = before[0]
        if session and session.get("kodi_invocation") and (
                not restored or restored == session["kodi_invocation"]):
            return False
        if not restored and not backend_media.absence_proven():
            return False
        def rpc(raw):
            with socket.create_connection(("127.0.0.1",9090),timeout=0.5) as conn:
                conn.settimeout(0.5)
                conn.sendall(raw.encode("utf-8"))
                data=bytearray()
                while len(data)<65536:
                    part=conn.recv(min(4096,65536-len(data)))
                    if not part:
                        break
                    data.extend(part)
                    try:
                        json.loads(data)
                        return bytes(data)
                    except (ValueError,UnicodeError):
                        continue
                raise ValueError("KODI_RPC")
        # No discovery, no credentials, no change to Kodi services/settings.
        return ((kodi.is_playback_idle(rpc) if restored else backend_media.absence_proven()) and
                tvh.check_tvh_activity(lambda path,**kw:_tvh_api_get_json(path,**dict(kw,timeout_s=1))).allowed
                and gaming_editorial.role()=="MASTER" and gaming.BOOT.read_text().strip()==boot
                and gaming_mixed.game_unit()[0]=="EXITED"
                and (gaming.recovery_safe()==restored if restored else backend_media.absence_proven())
                and retired_snapshot(q.ROOT,boot)==before)
    except Exception:
        return False


def main():
    try:
        profile=nav.PROFILE
        if not os.path.lexists(profile/delivery.CONFIG):
            print("EVIDENCE_DELIVERY=DISABLED")
            return 0
        ex.require(os.geteuid()==0 and gaming_editorial.role()=="MASTER","DELIVERY_MASTER")
        row=delivery.config(profile)
        credential=ex.load_key(profile)
        if not idle():
            print("EVIDENCE_DELIVERY=DEFERRED")
            return 0
        # Quiesce can reject or request a pause; network is outside gameplay.
        with q.operation(q.ROOT,worker="gaming_evidence_delivery",classification="DEFER"):
            result=delivery.deliver_one(profile,credential,row["receiver_id"],
                    lambda raw:delivery.exchange(delivery.ssh_args(row),raw,allowed=idle),allowed=idle)
        print("EVIDENCE_DELIVERY="+result)
        return 0
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError):
        print("EVIDENCE_DELIVERY=RETRY")
        return 1


if __name__=="__main__":
    raise SystemExit(main())
