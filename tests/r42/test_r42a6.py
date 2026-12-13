import unittest

from test_r42 import Backend


class IntegrationRegression(unittest.TestCase):

    def backend(self, total=3):

        b = Backend(total)
        self.addCleanup(b.close)

        return b

    def test_disabled_channel_not_modified(self):

        b = self.backend()

        uuid = sorted(b.channels)[0]

        b.channels[uuid]["enabled"] = False

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 2)
        self.assertNotIn(uuid, b.writes)

        self.assertEqual(
            b.channels[uuid]["autoname"], False
        )

        self.assertEqual(counts["excluded"], 1)

    def test_hidden_duplicate_link_detected(self):

        b = self.backend()

        original_get = b.get
        original_uuid = sorted(b.channels)[0]

        injected = False

        def get(endpoint, query=None, timeout_s=10):

            nonlocal injected

            query = query or {}

            if endpoint == "idnode/load" and not injected:

                injected = True

                extra = dict(
                    b.channels[original_uuid]
                )

                extra["uuid"] = f"{99999:032x}"
                extra["enabled"] = False
                extra["bouquet"] = ""

                b.channels[extra["uuid"]] = extra

            ok, code, data, message = original_get(
                endpoint, query, timeout_s
            )

            # Model the default grid hiding disabled channels.
            if (
                endpoint == "channel/grid"
                and query.get("all") != 1
            ):

                data["entries"] = [
                    row for row in data["entries"]
                    if row.get("enabled") is not False
                ]

                data["total"] = len(data["entries"])

            return ok, code, data, message

        b.get = get

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_disabled_inventory_keeps_reverse_links(self):

        b = self.backend()

        original = b.channels[sorted(b.channels)[0]]

        extra = dict(original)

        extra["uuid"] = f"{99999:032x}"
        extra["enabled"] = False
        extra["bouquet"] = ""

        b.channels[extra["uuid"]] = extra

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")

        self.assertNotIn(
            original["uuid"], b.writes
        )

        self.assertEqual(counts["ambiguous"], 1)

        self.assertEqual(len(b.writes), 2)

    def test_716_channels(self):

        b = self.backend(716)

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(counts["normalized"], 716)

        self.assertEqual(len(set(b.writes)), 716)
        self.assertEqual(len(b.baseline), 716)

        self.assertEqual(
            b.reads["mpegts/network/grid"], 16
        )

        print("FULL_INVENTORIES_716=16", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
