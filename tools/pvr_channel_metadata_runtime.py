"""R23 Tvheadend smoke test for an isolated builder container."""

from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from threading import Thread
import time
from unittest.mock import patch
from urllib.request import Request, urlopen

from lib import pvr_channel_metadata as metadata, pvr_http, pvr_native_playlist as native
from lib import tvheadend_activity as activity
from pvr_g3aq_htsp_identity_probe import receive, send

NET = "a" * 32
REAL_KODI = os.environ.get("R23_REAL_KODI") == "1"
pvr_http.TVH_HTTP_PORT = 39981
pvr_http._tvh_get_http_auth = lambda: ("", "")
get = pvr_http._tvh_api_get_json
post = pvr_http._tvh_api_post_form


def grid(endpoint):
    return metadata.convergence._grid(get, endpoint)


def rpc(method, **kwargs):
    payload = json.dumps(dict(jsonrpc="2.0", method=method, id=1,
                              params=kwargs.get("params", {})))
    try:
        result = json.loads(kodi_rpc(payload))
    except OSError:
        return False, None, None
    return "result" in result, result.get("result"), result.get("error")


def kodi_rpc(payload):
    request = Request("http://127.0.0.1:39980/jsonrpc", payload.encode(),
                      {"Content-Type": "application/json"})
    with urlopen(request, timeout=3) as response:
        return response.read()


def kodi_id(name):
    for _ in range(160):
        ok, result, _ = rpc("PVR.GetChannels", params={"channelgroupid": "alltv"})
        if ok:
            rows = [row for row in result["channels"] if row["label"] == name]
            if len(rows) == 1:
                return rows[0]["channelid"]
        time.sleep(.25)
    raise RuntimeError("Kodi channel did not converge")


def htsp_channel(name):
    with socket.create_connection(("127.0.0.1", 39982), timeout=3) as sock:
        send(sock, "hello", 1)
        assert receive(sock)["seq"] == 1
        send(sock, "enableAsyncMetadata", 2)
        for _ in range(250):
            message = receive(sock)
            if message.get("method") == "channelAdd" and message.get("channelName") == name:
                return message["channelId"]
            if message.get("method") == "initialSyncCompleted":
                break
    raise RuntimeError("HTSP channel absent")


def tvh_activity():
    ok, _, data, _ = get("status/activity")
    assert ok
    return activity.evaluate_tvh_activity(data)


def timer_identity():
    timer, = grid("dvr/entry/grid_upcoming")
    return tuple(timer[key] for key in ("uuid", "channel", "start", "stop", "config_name"))


class FixtureHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError):
            # Kodi or Tvheadend can close the fixture when playback stops.
            pass


@contextmanager
def source():
    fixture = os.environ.get("R23_HLS_FIXTURE")
    if not fixture:
        yield "http://127.0.0.1:39999/live/fixture/token/73.m3u8"
        return
    handler = partial(FixtureHandler, directory=fixture)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/index.m3u8"
        finally:
            server.shutdown()
            worker.join(timeout=3)


def await_condition(check):
    for _ in range(160):
        value = check()
        if value:
            return value
        time.sleep(.25)
    raise RuntimeError("Activity or recording state did not converge")


def finished_recording():
    recordings = grid("dvr/entry/grid_finished")
    if not recordings:
        return None
    recording, = recordings
    filename = Path(recording["filename"])
    assert filename.stat().st_size > 0
    return (recording["uuid"], recording["channel"], recording["start"], recording["stop"],
            hashlib.sha256(filename.read_bytes()).hexdigest())


def main():
    with tempfile.TemporaryDirectory() as temp, source() as url:
        root = Path(temp)
        config = root / "tvheadend"
        local = root / "playlist.m3u"
        network = config / "input/iptv/networks" / NET
        network.mkdir(parents=True)
        (network / "config").write_text(json.dumps({
            "class": "iptv_auto_network", "networkname": "R23",
            "url": local.as_uri(), "enabled": True, "skipinitscan": True,
            "idlescan": False, "scan_create": False, "service_sid": 1,
            "bouquet": True, "refetch_period": 60,
        }))
        local.write_text('#EXTM3U\n#EXTINF:-1 CUID="941" tvh-chnum="1" tvg-chno="1" '
                         'group-title="TV",Alpha HDR\n' + url + '\n')
        policy = root / "policy"
        policy.write_text(json.dumps(dict(hls_template_sha256="a" * 64)))

        def start():
            return subprocess.Popen([
                "/binary/tvheadend", "-c", str(config), "-C", "--noacl", "--nosatipcli",
                "--http_port", "39981", "--htsp_port", "39982", "--bindaddr", "127.0.0.1"
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def await_channel(child):
            for _ in range(120):
                assert child.poll() is None
                try:
                    rows = grid("channel/grid")
                    if len(rows) == 1:
                        return rows[0]
                except ValueError:
                    pass
                time.sleep(.25)
            print({e: len(grid(e)) for e in ("mpegts/network/grid", "mpegts/mux/grid",
                                              "mpegts/service/grid", "bouquet/grid", "channel/grid")})
            raise RuntimeError("Channel absent")

        def idle():
            return (activity.check_activity(kodi_rpc, get) if REAL_KODI else tvh_activity()).allowed

        def repair():
            with patch.object(metadata, "TRANSITION_POLICY", policy):
                return metadata.repair(get, post, idle, lambda: None, local, NET,
                                       native.digest(local.read_bytes()), "a" * 64,
                                       remember=lambda _uuid: None)

        child = start()
        try:
            for _ in range(120):
                try:
                    mux, = grid("mpegts/mux/grid")
                    service, = grid("mpegts/service/grid")
                    bouquet, = [b for b in grid("bouquet/grid")
                                if b.get("source") == "iptv-network://" + NET]
                    break
                except ValueError:
                    time.sleep(.25)
            else:
                raise RuntimeError("Managed network not available")

            if not grid("channel/grid"):
                ok, code, _ = post("channel/create", {"conf": json.dumps(dict(
                    bouquet=bouquet["uuid"], services=[service["uuid"]], number=1, enabled=True))})
                assert ok, code
            channel = await_channel(child)
            uuid = channel["uuid"]
            assert post("idnode/save", {"node": json.dumps({"uuid": uuid, "name": "|ES| Alpha FHD", "autoname": False})})[0]
            channel = await_channel(child)
            assert channel["autoname"] is False
            assert channel["name"] == "|ES| Alpha FHD"
            print("NATIVE_FIXED_NAME=PASS", flush=True)
            before_htsp = htsp_channel("|ES| Alpha FHD")
            start_time = int(time.time()) + 240
            ok, code, _ = post("dvr/entry/create", {"conf": json.dumps(dict(
                channel=uuid, start=start_time, stop=start_time + 600, disp_title="R23 timer"))})
            assert ok, code
            timer = timer_identity()
            assert tvh_activity().status == activity.DEFERRED_UPCOMING_RECORDING
            assert repair()[0] == "DEFERRED_CHANNEL_METADATA_ACTIVITY"
            assert await_channel(child)["autoname"] is False
            assert post("idnode/save", {"node": json.dumps(dict(
                uuid=timer[0], start=start_time + 7200, stop=start_time + 7800))})[0]
            timer = timer_identity()
            assert tvh_activity().allowed
            print("NATIVE_UPCOMING_RECORDING_GUARD=PASS", flush=True)
            recorded = None
            if REAL_KODI and os.environ.get("R23_HLS_FIXTURE"):
                player_uuid = kodi_id("|ES| Alpha FHD")
                assert rpc("Player.Open", params={"item": {"channelid": player_uuid}})[0]
                players = await_condition(lambda: rpc("Player.GetActivePlayers")[1])
                assert activity.check_activity(kodi_rpc, get).status == activity.DEFERRED_KODI_PLAYBACK
                assert repair()[0] == "DEFERRED_CHANNEL_METADATA_ACTIVITY"
                assert rpc("Player.Stop", params={"playerid": players[0]["playerid"]})[0]
                await_condition(idle)
                print("REAL_KODI_PLAYBACK_GUARD=PASS", flush=True)

                recordings = root / "recordings"
                recordings.mkdir()
                assert post("idnode/save", {"node": json.dumps(dict(
                    uuid=timer[-1], storage=str(recordings), pre_extra_time=0, post_extra_time=0))})[0]
                now = int(time.time())
                ok, code, _ = post("dvr/entry/create", {"conf": json.dumps(dict(
                    channel=uuid, config_name=timer[-1], start=now + 3, stop=now + 18,
                    start_extra=0, stop_extra=0, disp_title="R23 recording"))})
                assert ok, code
                await_condition(lambda: tvh_activity().status == activity.DEFERRED_RECORDING)
                assert repair()[0] == "DEFERRED_CHANNEL_METADATA_ACTIVITY"
                assert await_channel(child)["autoname"] is False
                recorded = await_condition(finished_recording)
                await_condition(idle)
                print("NATIVE_ACTIVE_RECORDING_GUARD=PASS", flush=True)
            if REAL_KODI:
                before_kodi = kodi_id("|ES| Alpha FHD")
                plan = dict(schema=1, network=NET, old_sha256="b" * 64, hls_template_sha256="a" * 64,
                            restart_until=0, transport_origin="http://127.0.0.1:39999",
                            identity_changes={key: [] for key in native.ATTESTATIONS},
                            kodi=dict(present=["Alpha HDR"], absent=["|ES| Alpha FHD"], groups=[]))
                approval, receipt = root / "approval", root / "receipt"
                native.write_receipt(approval, plan)
                native.write_receipt(receipt, dict(
                    network=NET, phase="restart_attempted", target=native.digest(local.read_bytes()),
                    approval=native.digest(json.dumps(plan, sort_keys=True).encode())))
                assert not native.kodi_converged(rpc, plan["kodi"])
                with patch.object(metadata, "TRANSITION_POLICY", policy), patch.object(
                        metadata.convergence, "PLAYLIST_URL", local.as_uri()):
                    for _ in range(80):
                        result = native.coordinate(
                            "21", ("hls", {"version": "21.3.21"}, child.pid), "",
                            api_get=get, post=post, idle=idle, restart=lambda: None,
                            rpc=rpc, recheck=lambda: None, receipt=receipt, approval=approval,
                            config=config, playlist=local, log=print)
                        if result["status"] == "UPDATED":
                            break
                        assert result["status"] in (
                            "DEFERRED_KODI_CONVERGENCE", "DEFERRED_CHANNEL_METADATA_PERSISTENCE"
                        ), result
                        time.sleep(.25)
                    assert result["status"] == "UPDATED" and not receipt.exists()
                assert kodi_id("Alpha HDR") == before_kodi
                print("REAL_KODI_CONVERGENCE_AND_IDENTITY=PASS", flush=True)
            else:
                status, counts = repair()
                print(status, counts, flush=True)
                assert status == "CHECK_KODI" and counts["normalized"] == 1
            assert htsp_channel("Alpha HDR") == before_htsp
            assert timer_identity() == timer
            if recorded:
                assert finished_recording() == recorded
                print("NATIVE_RECORDING_IDENTITY_AND_BYTES=PASS", flush=True)
            print("NATIVE_HTSP_AND_TIMER_IDENTITY=PASS", flush=True)
            child.terminate()
            assert child.wait(timeout=12) == 0
            child = start()
            after = await_channel(child)
            assert after["uuid"] == uuid and after["autoname"] is True and after["name"] == "Alpha HDR"
            assert grid("mpegts/mux/grid")[0]["uuid"] == mux["uuid"]
            assert grid("mpegts/service/grid")[0]["uuid"] == service["uuid"]
            assert timer_identity() == timer
            if recorded:
                assert finished_recording() == recorded
            assert repair()[1]["normalized"] == 0
            print("NATIVE_RESTART_UUIDS_AND_IDEMPOTENCE=PASS", flush=True)
            child.terminate()
            assert child.wait(timeout=12) == 0
            local.write_text(local.read_text().replace("Alpha HDR", "Alpha HD"))
            child = start()
            for _ in range(60):
                after = await_channel(child)
                if after["name"] == "Alpha HD":
                    break
                time.sleep(.25)
            assert after["uuid"] == uuid and after["autoname"] is True and after["name"] == "Alpha HD"
            assert grid("mpegts/mux/grid")[0]["uuid"] == mux["uuid"]
            print("NATIVE_LATER_RENAME=PASS", flush=True)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=12)


if __name__ == "__main__":
    main()
