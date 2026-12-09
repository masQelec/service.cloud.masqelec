"""R23-B laboratory profile with 716 channels and a real Kodi HTSP client."""

import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from unittest.mock import patch

from lib import pvr_channel_metadata as metadata, pvr_native_playlist as native
from pvr_g3aq_htsp_identity_probe import receive, send
from pvr_channel_metadata_runtime import get, grid, post, rpc, tvh_activity

NET = "a" * 32
CASES = (
    ("941", "|ES| A3SERIES", "A3SERIES HD"), ("189", "|ES| AMC", "AMC"),
    ("246", "|ES| LA 2 FHD", "LA 2 FHD"), ("216", "|ES| AMC LIVING FHD", "AMC LIVING FHD"),
    ("4", "|ES| M+ LALIGA FHD", "M+ LALIGA HDR"), ("942", "|ES| FDF FHD", "FDF"),
)
CASES += tuple((str(10000 + n), f"Nombre fijo {n} SD" if n <= 115 else f"Canal sintético {n} HD",
                f"Canal sintético {n} HD") for n in range(7, 717))


def kodi_channels(names):
    for _ in range(240):
        ok, result, _ = rpc("PVR.GetChannels", params={"channelgroupid": "alltv"})
        if ok and len(result["channels"]) == len(names):
            channels = {row["label"]: row["channelid"] for row in result["channels"]}
            if set(channels) == names:
                return channels
        time.sleep(.25)
    raise RuntimeError("Kodi channel inventory did not converge")


def htsp_channels():
    with socket.create_connection(("127.0.0.1", 39982), timeout=5) as sock:
        send(sock, "hello", 1)
        assert receive(sock)["seq"] == 1
        send(sock, "enableAsyncMetadata", 2)
        channels = {}
        for _ in range(3000):
            message = receive(sock)
            if message.get("method") == "channelAdd":
                channels[message["channelName"]] = message["channelId"]
            if message.get("method") == "initialSyncCompleted":
                assert len(channels) == len(CASES)
                return channels
    raise RuntimeError("HTSP inventory incomplete")


def idle():
    return tvh_activity().allowed


def setup(root, config, playlist):
    network = config / "input/iptv/networks" / NET
    network.mkdir(parents=True)
    (network / "config").write_text(json.dumps({
        "class": "iptv_auto_network", "networkname": "R23-B synthetic",
        "url": playlist.as_uri(), "enabled": True, "skipinitscan": True,
        "idlescan": False, "scan_create": False, "service_sid": 1,
        "bouquet": True, "refetch_period": 60,
    }))
    items = ["#EXTM3U"]
    for number, (cuid, _, label) in enumerate(CASES, 1):
        items.extend([
            f'#EXTINF:-1 CUID="{cuid}" tvh-chnum="{number}" tvg-chno="{number}" group-title="TV",{label}',
            f"http://127.0.0.1:39999/live/fixture/token/{number}.m3u8",
        ])
    playlist.write_text("\n".join(items) + "\n")
    policy = root / "policy"
    policy.write_text(json.dumps(dict(hls_template_sha256="a" * 64)))
    return policy


def seed_channels():
    for _ in range(160):
        try:
            muxes = grid("mpegts/mux/grid")
            services = grid("mpegts/service/grid")
            bouquet, = [b for b in grid("bouquet/grid") if b.get("source") == "iptv-network://" + NET]
            if len(muxes) == len(services) == len(CASES):
                break
        except ValueError:
            pass
        time.sleep(.25)
    else:
        raise RuntimeError("Native IPTV inventory unavailable")
    service_by_mux = {row["multiplex_uuid"]: row["uuid"] for row in services}
    existing = {row["number"] for row in grid("channel/grid")}
    for mux in muxes:
        number = mux["channel_number"]
        if number not in existing:
            ok, code, _ = post("channel/create", {"conf": json.dumps(dict(
                bouquet=bouquet["uuid"], services=[service_by_mux[mux["uuid"]]],
                number=number, enabled=True))})
            assert ok, code
    channels = {row["number"]: row for row in grid("channel/grid")}
    assert len(channels) == len(CASES)
    fixed = [dict(uuid=channels[n]["uuid"], name=old, autoname=False)
             for n, (_, old, target) in enumerate(CASES, 1) if old != target]
    assert post("idnode/save", {"node": json.dumps(fixed)})[0]
    return muxes, services


def start(config):
    return subprocess.Popen([
        "/binary/tvheadend", "-c", str(config), "-C", "--noacl", "--nosatipcli",
        "--http_port", "39981", "--htsp_port", "39982", "--bindaddr", "127.0.0.1",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        config = root / "tvheadend"
        playlist = root / "playlist.m3u"
        policy = setup(root, config, playlist)
        approval, receipt = root / "approval", root / "receipt"
        old_names = {old for _, old, _ in CASES}
        target_names = {target for _, _, target in CASES}
        plan = dict(schema=1, network=NET, old_sha256="b" * 64, hls_template_sha256="a" * 64,
                    restart_until=0, transport_origin="http://127.0.0.1:39999",
                    identity_changes={key: [] for key in native.ATTESTATIONS},
                    kodi=dict(present=sorted(target_names), absent=sorted(old_names-target_names), groups=[]))
        target = native.digest(playlist.read_bytes())
        native.write_receipt(approval, plan)
        native.write_receipt(receipt, dict(network=NET, phase="restart_attempted", target=target,
                             approval=native.digest(json.dumps(plan, sort_keys=True).encode())))
        child = start(config)
        writes = []

        def counted_post(endpoint, form, **kwargs):
            assert endpoint == "idnode/save"
            node = json.loads(form["node"])
            assert node == dict(uuid=node["uuid"], autoname=True)
            writes.append(node["uuid"])
            return post(endpoint, form, **kwargs)

        try:
            old_muxes, old_services = seed_channels()
            before = {row["uuid"]: row for row in grid("channel/grid")}
            expected = {row["uuid"] for row in before.values() if not row["autoname"]}
            assert len(before) == 716 and len(expected) == 115
            old_kodi = kodi_channels(old_names)
            old_htsp = htsp_channels()
            assert not native.kodi_converged(rpc, plan["kodi"])
            print("LARGE_NATIVE_BASELINE=716/601/115", flush=True)
            with patch.object(metadata, "TRANSITION_POLICY", policy), patch.object(
                    metadata.convergence, "PLAYLIST_URL", playlist.as_uri()):
                for _ in range(90):
                    result = native.coordinate(
                        "21", ("hls", {"version": "21.3.21"}, child.pid), "",
                        api_get=get, post=counted_post, idle=idle, restart=lambda: None,
                        rpc=rpc, recheck=lambda: None, receipt=receipt, approval=approval,
                        config=config, playlist=playlist, log=print)
                    if result["status"] == "UPDATED":
                        break
                    assert result["status"] in (
                        "DEFERRED_CHANNEL_METADATA_PERSISTENCE", "DEFERRED_KODI_CONVERGENCE"), result
                    time.sleep(.25)
                assert result["status"] == "UPDATED" and not receipt.exists()
                assert len(writes) == 115 and set(writes) == expected
                status, counts = metadata.repair(get, counted_post, idle, lambda: None, playlist, NET,
                                                  target, plan["hls_template_sha256"],
                                                  remember=lambda _: None)
                assert status == "CHECK_KODI" and counts["unchanged"] == 716 and len(writes) == 115
            new_kodi = kodi_channels(target_names)
            new_htsp = htsp_channels()
            assert all(old_kodi[old] == new_kodi[label] and old_htsp[old] == new_htsp[label]
                       for _, old, label in CASES)
            after = {row["uuid"]: row for row in grid("channel/grid")}
            assert before.keys() == after.keys()
            preserved = ("bouquet", "services", "number", "enabled", "tags", "icon", "epgauto")
            assert all(after[uuid].get(key) == row.get(key) for uuid, row in before.items()
                       for key in preserved)
            for original, endpoint in ((old_muxes, "mpegts/mux/grid"),
                                       (old_services, "mpegts/service/grid")):
                assert {row["uuid"] for row in original} == {row["uuid"] for row in grid(endpoint)}
            print("LARGE_NATIVE_115_WRITES_AND_716_IDENTITIES=PASS", flush=True)
            child.terminate()
            assert child.wait(timeout=12) == 0
            child = start(config)
            for _ in range(160):
                try:
                    restarted = grid("channel/grid")
                    if len(restarted) == len(CASES):
                        break
                except ValueError:
                    pass
                time.sleep(.25)
            else:
                raise RuntimeError("Channel inventory unavailable after restart")
            assert {row["uuid"] for row in restarted} == before.keys()
            assert all(row["autoname"] is True for row in restarted)
            assert htsp_channels() == new_htsp
            assert kodi_channels(target_names) == new_kodi
            print("LARGE_NATIVE_716_RESTARTED_AND_PERSISTED=PASS", flush=True)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=12)
if __name__ == "__main__":
    main()
