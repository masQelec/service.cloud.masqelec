import sys
import json
import hashlib
import tempfile
import importlib.util
import unittest

from pathlib import Path
from unittest.mock import patch
from collections import Counter

lab = Path(__file__).parent

spec = importlib.util.spec_from_file_location(
    "r42_candidate",
    lab / "pvr_channel_metadata.py"
)

module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Backend:

    def __init__(self, total=120):

        self.total = total
        self.network = f"{1:032x}"
        self.bouquet = f"{2:032x}"

        self.channels = {}
        self.services = {}
        self.muxes = {}

        self.reads = Counter()
        self.writes = []
        self.remembered = []
        self.baseline = {}

        self.fail_selective = False
        self.corrupt_after = False
        self.fail_write = False
        self.activity_limit = None
        self.duplicate_after_batch = False

        self.temp = tempfile.TemporaryDirectory()
        self.playlist = Path(
            self.temp.name
        ) / "playlist.m3u"

        lines = ["#EXTM3U"]

        for n in range(1, total + 1):

            channel = f"{10000+n:032x}"
            service = f"{20000+n:032x}"
            mux = f"{30000+n:032x}"

            name = f"Channel {n}"
            url = f"http://example.invalid/{n}.m3u8"

            lines += [
                f'#EXTINF:-1 CUID="{n}" '
                f'tvh-chnum="{n}" tvg-chno="{n}" '
                f'tvg-id="epg-{n}" '
                f'group-title="TEST",{name}',
                url
            ]

            self.channels[channel] = {
                "uuid": channel,
                "name": f"Old {n}",
                "autoname": False,
                "bouquet": self.bouquet,
                "services": [service],
                "number": n,
                "enabled": True,
                "tags": [],
                "epgauto": False,
                "epggrab": [],
                "dvr_pre_time": 0,
                "dvr_pst_time": 0,
                "icon": "",
            }

            self.services[service] = {
                "uuid": service,
                "multiplex_uuid": mux,
            }

            self.muxes[mux] = {
                "uuid": mux,
                "network_uuid": self.network,
                "iptv_cuid": str(n),
                "iptv_url": url,
                "iptv_sname": name,
                "channel_number": n,
            }

        self.raw = (
            "\n".join(lines) + "\n"
        ).encode()

        self.playlist.write_bytes(self.raw)

        self.target = hashlib.sha256(
            self.raw
        ).hexdigest()

        self.policy = Path(
            self.temp.name
        ) / "policy.json"

        self.policy.write_text(json.dumps({
            "hls_template_sha256": "test-template"
        }))

    def get(self, endpoint, query=None, timeout_s=10):

        self.reads[endpoint] += 1

        grids = {
            "mpegts/network/grid": [{
                "uuid": self.network,
                "url": "file://" + str(self.playlist),
                "num_mux": self.total,
            }],
            "bouquet/grid": [{
                "uuid": self.bouquet,
                "source": "iptv-network://" + self.network,
            }],
            "channel/grid": list(self.channels.values()),
            "mpegts/service/grid": list(self.services.values()),
            "mpegts/mux/grid": list(self.muxes.values()),
        }

        if endpoint == "idnode/load":

            uuid = query["uuid"]

            uuids = (
                json.loads(uuid)
                if uuid.startswith("[")
                else [uuid]
            )

            nodes = {
                **self.channels,
                **self.services,
                **self.muxes
            }

            rows = [
                nodes[uuid]
                for uuid in uuids
                if uuid in nodes
            ]

            if self.fail_selective:
                rows = []

        else:

            rows = grids[endpoint]

        # A real HTTP response returns independent objects.
        data = json.loads(json.dumps({
            "entries": rows,
            "total": len(rows),
        }))

        return True, 200, data, ""

    def post(self, endpoint, form, timeout_s=15):

        assert endpoint == "idnode/save"

        payload = json.loads(form["node"])
        uuid = payload["uuid"]

        assert set(payload) == {"uuid", "autoname"}
        assert payload["autoname"] is True

        # The durable claim must precede every write.
        assert uuid in self.remembered

        if self.fail_write:
            return False, 500, ""

        row = self.channels[uuid]

        service = self.services[row["services"][0]]

        mux = self.muxes[service["multiplex_uuid"]]

        row["autoname"] = True
        row["name"] = mux["iptv_sname"]

        self.writes.append(uuid)

        if self.corrupt_after:
            row["number"] = 9999

        if (
            self.duplicate_after_batch
            and len(self.writes) == 50
        ):

            extra = dict(row)
            extra["uuid"] = f"{99999:032x}"
            extra["bouquet"] = ""

            self.channels[extra["uuid"]] = extra

        return True, 200, "{}"

    def idle(self):

        return (
            self.activity_limit is None
            or len(self.writes) < self.activity_limit
        )

    def remember(self, uuid, proof):

        if uuid in self.baseline:
            assert self.baseline[uuid] == proof
            return

        self.baseline[uuid] = dict(proof)
        self.remembered.append(uuid)

    def run(self, template="test-template"):

        with patch.object(
            module, "TRANSITION_POLICY", self.policy
        ):

            return module.repair(
                self.get,
                self.post,
                self.idle,
                lambda: None,
                self.playlist,
                self.network,
                self.target,
                template,
                remember=self.remember,
                baseline=self.baseline,
            )

    def close(self):
        self.temp.cleanup()


class Regression(unittest.TestCase):

    def backend(self, total=120):

        backend = Backend(total)

        self.addCleanup(backend.close)

        return backend

    def test_complete_repair(self):

        b = self.backend()

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(counts["normalized"], 120)
        self.assertEqual(len(b.writes), 120)
        self.assertEqual(b.writes, b.remembered)

        self.assertEqual(
            b.reads["mpegts/network/grid"], 4
        )

        print("FULL_INVENTORIES_120=4", flush=True)

    def test_activity_stops_writes(self):

        b = self.backend()
        b.activity_limit = 7

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_ACTIVITY"
        )

        self.assertEqual(len(b.writes), 7)

    def test_resume_after_activity(self):

        b = self.backend()
        b.activity_limit = 7

        b.run()

        b.activity_limit = None

        status, _ = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 120)
        self.assertEqual(len(set(b.writes)), 120)

    def test_incomplete_selective_response(self):

        b = self.backend()
        b.fail_selective = True

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_write_failure(self):

        b = self.backend()
        b.fail_write = True

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_RECOVERY"
        )

        self.assertEqual(b.writes, [])
        self.assertEqual(len(b.remembered), 1)

    def test_protected_field_changed(self):

        b = self.backend()
        b.corrupt_after = True

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_RECOVERY"
        )

        self.assertEqual(len(b.writes), 1)

    def test_global_link_conflict(self):

        b = self.backend()
        b.duplicate_after_batch = True

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 50)

    def test_wrong_template(self):

        b = self.backend()

        status, _ = b.run("unexpected")

        self.assertEqual(status, "SKIPPED")
        self.assertEqual(b.writes, [])

    def test_already_normalized(self):

        b = self.backend()

        b.run()
        b.writes.clear()

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(counts["normalized"], 0)
        self.assertEqual(b.writes, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
