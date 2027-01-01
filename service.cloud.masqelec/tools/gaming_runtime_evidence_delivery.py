"""One timer tick. Disabled until private opt-in and separate lab authorization."""
import json
import os
from pathlib import Path
import socket
import subprocess
from lib import gaming_runtime_evidence_delivery as delivery
from lib import gaming_runtime_evidence_export as ex
from lib import gaming, gaming_editorial, gaming_navigation as nav, quiesce as q


def idle():
    # Use existing absence proof or a positive local Kodi response; unknown => defer.
    from lib import backend_media, tvheadend_activity as tvh
    from lib import rclone_two_mount_kodi_idle as kodi
    from lib.pvr_http import _tvh_api_get_json
    try:
        if gaming_editorial.role()!="MASTER" or q.closed(q.ROOT) or any(q.read_state(q.ROOT,name) is not None
                                  for name in (gaming.SESSION,gaming.MIXED_GAME)):
            return False
        from lib import gaming_mixed
        if q.read_state(q.ROOT,gaming_mixed.VIEW) is not None:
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
        return ((kodi.is_playback_idle(rpc) or backend_media.absence_proven()) and
                tvh.check_tvh_activity(lambda path,**kw:_tvh_api_get_json(path,**dict(kw,timeout_s=1))).allowed
                and gaming_editorial.role()=="MASTER" and not q.closed(q.ROOT)
                and all(q.read_state(q.ROOT,name) is None for name in
                        (gaming.SESSION,gaming.MIXED_GAME,gaming_mixed.VIEW)))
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
