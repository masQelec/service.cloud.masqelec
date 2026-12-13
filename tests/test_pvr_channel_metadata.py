import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import pvr_channel_metadata as metadata
from lib import pvr_native_playlist as native
from lib import pvr_hts_update
import test_pvr_native_integration


BOUQUET = "2" * 32


class ChannelMetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.playlist = self.root / "playlist.m3u"
        self.receipt = self.root / "receipt"
        self.approval = self.root / "approval"
        self.network = "1" * 32
        self.channels = []
        self.muxes = []
        self.services = []
        self.saved = self.root / "channel/config"
        self.saved.mkdir(parents=True)
        self.persist_writes = True
        self.posts = []
        self.idle = True
        self.fail_on = None
        self.raw = "#EXTM3U\n"
        self.add("A3SERIES HD", "|ES| A3SERIES")
        self.add("LA 2 FHD", "|ES| LA 2 SD")
        self.add("LALIGA HDR", "|ES| LALIGA FHD")
        self.playlist.write_text(self.raw)
        self.target = native.digest(self.raw.encode())
        self.plan = dict(schema=1, network=self.network, old_sha256="b" * 64,
                         hls_template_sha256="a" * 64, restart_until=0,
                         transport_origin="http://example.invalid",
                         identity_changes={key: [] for key in native.ATTESTATIONS},
                         kodi=dict(present=["A3SERIES HD", "LA 2 FHD", "LALIGA HDR"],
                                   absent=[], groups=[]))
        native.write_receipt(self.approval, self.plan)
        native.write_receipt(self.receipt, dict(
            approval=native.digest(json.dumps(self.plan, sort_keys=True).encode()),
            network=self.network, target=self.target, phase="restart_attempted"))
        self.grids = {"mpegts/network/grid": [{"uuid": self.network, "url": self.playlist.as_uri(),
                                              "num_mux": len(self.muxes)}],
                      "bouquet/grid": [{"uuid": BOUQUET, "source": "iptv-network://" + self.network}],
                      "mpegts/mux/grid": self.muxes, "mpegts/service/grid": self.services,
                      "channel/grid": self.channels}
        policy = self.root / "policy"
        policy.write_text(json.dumps(dict(hls_template_sha256=self.plan["hls_template_sha256"])))
        self.enterContext(patch.object(metadata, "TRANSITION_POLICY", policy))
        self.enterContext(patch.object(metadata.convergence, "PLAYLIST_URL", self.playlist.as_uri()))

    def add(self, target, old, cuid=None):
        n = len(self.muxes) + 1
        cuid = cuid or str(n)
        url = f"http://example.invalid/live/synthetic/token/{n}.m3u8"
        self.raw += (f'#EXTINF:-1 CUID="{cuid}" tvh-chnum="{n}" tvg-chno="{n}" '
                     f'group-title="TV",{target}\n{url}\n')
        mux, service, channel = (f"{offset + n:032x}" for offset in (20000, 40000, 60000))
        self.muxes.append(dict(uuid=mux, network_uuid=self.network, iptv_cuid=cuid,
                               iptv_url=url, iptv_sname=target, channel_number=str(n)))
        self.services.append(dict(uuid=service, multiplex_uuid=mux,
                                  svcname="Service01" if n == 1 else old))
        self.channels.append(dict(uuid=channel, bouquet=BOUQUET, services=[service],
                                  name=old, number=str(n), autoname=old == target,
                                  tags=["tag"], epgauto=False, epggrab=["epg"], icon="custom",
                                  enabled=True, dvr_pre_time=0, dvr_pst_time=0))

    def get(self, endpoint, **kwargs):

        query = kwargs.get("query") or {}

        if endpoint == "idnode/load":

            uuid = query["uuid"]

            uuids = (
                json.loads(uuid)
                if uuid.startswith("[")
                else [uuid]
            )

            nodes = {
                row["uuid"]: row
                for rows in self.grids.values()
                for row in rows
            }

            rows = [
                nodes[uuid]
                for uuid in uuids
                if uuid in nodes
            ]

        else:
            rows = self.grids[endpoint]

        # HTTP responses are independent snapshots.
        rows = json.loads(json.dumps(rows))

        if query.get("list"):

            fields = set(query["list"].split(","))
            fields.add("uuid")

            rows = [
                {
                    key: value
                    for key, value in row.items()
                    if key in fields
                }
                for row in rows
            ]

        return True, 200, {"entries": rows, "total": len(rows)}, ""

    def post(self, endpoint, fields, **kwargs):
        self.assertEqual(endpoint, "idnode/save")
        node = json.loads(fields["node"])
        self.assertEqual(node, dict(uuid=node["uuid"], autoname=True))
        self.posts.append(node["uuid"])
        if self.fail_on == len(self.posts):
            return False, 503, ""
        index = next(i for i, channel in enumerate(self.channels) if channel["uuid"] == node["uuid"])
        self.channels[index] = dict(self.channels[index], name=self.muxes[index]["iptv_sname"],
                                    autoname=True)
        if self.persist_writes:
            (self.saved / node["uuid"]).write_text("{}")
        return True, 200, ""

    def rpc(self, method, **kwargs):
        if method == "PVR.GetProperties":
            return True, {"available": True}, None

        self.assertEqual(method, "PVR.GetChannels")

        rows = [{"label": row["name"]} for row in self.channels]

        return True, {
            "channels": rows,
            "limits": {
                "start": 0,
                "end": len(rows),
                "total": len(rows),
            }
        }, None

    def coordinate(self):
        return native.coordinate(
            "21", ("hls", {"version": "21.3.21"}, 123), "", api_get=self.get,
            post=self.post, idle=lambda: self.idle, restart=self.fail, rpc=self.rpc,
            recheck=lambda: None, receipt=self.receipt, approval=self.approval,
            config=self.root, playlist=self.playlist)

    def repair(self, idle=None, api_get=None):
        baseline = {}
        return metadata.repair(api_get or self.get, self.post, idle or (lambda: self.idle),
                               lambda: None, self.playlist, self.network, self.target,
                               self.plan["hls_template_sha256"], remember=lambda uuid, proof: baseline.update({uuid: proof}),
                               baseline=baseline)

    def test_pending_receipt_recovers_after_partial_write(self):
        self.assertFalse(native.kodi_converged(self.rpc, self.plan["kodi"]))
        self.fail_on = 2
        before = [dict(row) for row in self.channels]
        self.assertEqual(self.coordinate()["status"], "DEFERRED_CHANNEL_METADATA_RECOVERY")
        self.assertTrue(self.receipt.exists())
        self.assertEqual(self.coordinate()["status"], "UPDATED")
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.posts.count(before[0]["uuid"]), 1)
        for old, new in zip(before, self.channels):
            self.assertEqual({**new, "name": old["name"], "autoname": False}, old)
        self.assertEqual(self.repair()[1]["normalized"], 0)

    def test_api_success_waits_for_durable_tvheadend_save(self):
        self.persist_writes = False
        self.assertEqual(self.coordinate()["status"], "DEFERRED_CHANNEL_METADATA_PERSISTENCE")
        self.assertTrue(native.kodi_converged(self.rpc, self.plan["kodi"]))
        self.assertEqual(native.read_private(self.receipt)["metadata_pending"], self.posts)
        for uuid in self.posts:
            (self.saved / uuid).write_text("{}")
        self.assertEqual(self.coordinate()["status"], "UPDATED")
        self.assertEqual(len(self.posts), 3)

    def test_managed_name_is_authoritative_and_other_channels_are_untouched(self):
        self.channels[0]["name"] = "Mis series"
        self.channels[1]["bouquet"] = "f" * 32
        self.channels[2]["bouquet"] = ""
        status, counts = self.repair()
        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(counts["examined"], 1)
        self.assertEqual(counts["normalized"], 1)
        self.assertEqual(self.posts, [self.channels[0]["uuid"]])
        self.assertEqual(self.channels[0]["name"], "A3SERIES HD")
        self.assertEqual(self.channels[1]["name"], "|ES| LA 2 SD")
        self.assertEqual(self.channels[2]["name"], "|ES| LALIGA FHD")

    def test_duplicate_names_use_distinct_cuids(self):
        self.muxes[1]["iptv_sname"] = "A3SERIES HD"
        self.raw = self.raw.replace(",LA 2 FHD", ",A3SERIES HD")
        self.target = native.digest(self.raw.encode())
        self.playlist.write_text(self.raw)
        self.assertEqual(self.repair()[1]["normalized"], 3)
        self.assertNotEqual(self.channels[0]["uuid"], self.channels[1]["uuid"])

    def test_bad_mux_identity_never_writes(self):
        for field, value in (("iptv_cuid", ""), ("iptv_cuid", "2"),
                             ("iptv_url", "http://example.invalid/different"),
                             ("network_uuid", "f" * 32), ("iptv_sname", "Unexpected")):
            with self.subTest(field=field, value=value), patch.dict(self.muxes[0], {field: value}):
                self.assertEqual(self.repair()[0], "DEFERRED_CHANNEL_METADATA_REVIEW")
        self.assertFalse(self.posts)

    def test_incomplete_api_and_activity_defer(self):
        def incomplete(endpoint, **kwargs):
            if endpoint == "bouquet/grid":
                return True, 200, dict(entries=[], total=1), ""
            return self.get(endpoint, **kwargs)
        self.assertEqual(self.repair(api_get=incomplete)[0], "DEFERRED_CHANNEL_METADATA_REVIEW")
        self.idle = False
        self.assertEqual(self.coordinate()["status"], "DEFERRED_CHANNEL_METADATA_ACTIVITY")
        self.assertTrue(self.receipt.exists())
        self.assertFalse(self.posts)

    def test_playlist_changes_after_activity_check(self):
        def idle():
            self.playlist.write_text("invalid")
            return True
        self.assertEqual(self.repair(idle=idle)[0], "DEFERRED_CHANNEL_METADATA_REVIEW")
        self.assertFalse(self.posts)

    def test_ambiguous_service_links_keep_pending_receipt(self):
        self.channels[0]["services"].append(self.services[1]["uuid"])
        self.assertEqual(self.coordinate()["status"], "DEFERRED_KODI_CONVERGENCE")
        self.assertTrue(self.receipt.exists())
        self.assertEqual(self.posts, [self.channels[2]["uuid"]])

    def test_716_channels_and_six_reported_names_close_the_pending_receipt(self):
        self.channels.clear()
        self.services.clear()
        self.muxes.clear()
        self.raw = "#EXTM3U\n"
        for cuid, old, target in (
            ("941", "|ES| A3SERIES", "A3SERIES HD"),
            ("189", "|ES| AMC", "AMC"),
            ("246", "|ES| LA 2 FHD", "LA 2 FHD"),
            ("216", "|ES| AMC LIVING FHD", "AMC LIVING FHD"),
            ("4", "|ES| M+ LALIGA FHD", "M+ LALIGA HDR"),
            ("942", "|ES| FDF FHD", "FDF"),
        ):
            self.add(target, old, cuid)
        for n in range(7, 717):
            target = f"Canal sintético {n} HD"
            self.add(target, f"Nombre fijo {n} SD" if n <= 115 else target, str(10000 + n))
        self.playlist.write_text(self.raw)
        self.target = native.digest(self.raw.encode())
        self.grids["mpegts/network/grid"][0]["num_mux"] = len(self.muxes)
        self.plan["kodi"]["present"] = [row["iptv_sname"] for row in self.muxes]
        native.write_receipt(self.approval, self.plan)
        native.write_receipt(self.receipt, dict(
            approval=native.digest(json.dumps(self.plan, sort_keys=True).encode()),
            network=self.network, target=self.target, phase="restart_attempted"))
        before = self.channels.copy()
        expected = {row["uuid"] for row in before if not row["autoname"]}
        self.assertEqual(len(expected), 115)
        self.assertFalse(native.kodi_converged(self.rpc, self.plan["kodi"]))
        self.assertEqual(self.coordinate()["status"], "UPDATED")
        self.assertEqual(len(self.posts), 115)
        self.assertEqual(set(self.posts), expected)
        self.assertFalse(self.receipt.exists())
        self.assertTrue(native.kodi_converged(self.rpc, self.plan["kodi"]))
        self.assertEqual(self.repair()[1], dict(examined=716, normalized=0, unchanged=716,
                                               excluded=0, ambiguous=0))
        for old, new in zip(before, self.channels):
            self.assertEqual({**new, "name": old["name"], "autoname": old["autoname"]}, old)

    def test_periodic_maintenance_reaches_existing_pvr_hts_stage(self):
        maintenance = test_pvr_native_integration.CoordinatorTests()
        self.addCleanup(maintenance.doCleanups)
        maintenance.setUp()
        maintenance.ns["native_playlist"].busy.side_effect = self.receipt.exists
        maintenance.playlist.side_effect = lambda *_args: self.coordinate()
        with patch.object(pvr_hts_update, "ACTIVE", self.root), patch.object(
            pvr_hts_update, "run", return_value="STAGED_FOR_BOOT"
        ) as updater, patch.dict(sys.modules, {"xbmc": SimpleNamespace(executeJSONRPC=self.rpc)}):
            self.idle = False
            self.assertEqual(maintenance.run_cycle()["status"], "DEFERRED")
            updater.assert_not_called()
            self.idle = True
            result = maintenance.run_cycle()
            self.assertEqual(result["status"], "DEFERRED")
            self.assertEqual(result["steps"]["playlist"], "UPDATED")
            self.assertEqual(result["steps"]["pvr_hts_update"], "STAGED_FOR_BOOT")
            self.assertFalse(self.receipt.exists())
            updater.assert_called_once()
