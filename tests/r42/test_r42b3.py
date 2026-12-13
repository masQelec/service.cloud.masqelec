import json
import unittest

from test_r42 import Backend, module


class OptionalPropertyTests(unittest.TestCase):

    def backend(self):

        b = Backend(3)

        self.addCleanup(b.close)

        return b

    def first(self, b):

        return sorted(b.channels)[0]

    def test_native_missing_icon(self):

        b = self.backend()

        for row in b.channels.values():
            del row["icon"]

        status, counts = b.run()

        self.assertEqual(status, "CHECK_KODI")
        self.assertEqual(counts["normalized"], 3)

        self.assertTrue(
            all("icon" not in row
                for row in b.channels.values())
        )

        self.assertTrue(
            module.verify_journal(
                b.get, b.playlist, b.network,
                b.target, b.baseline
            )
        )

    def test_missing_icon_during_activity(self):

        b = self.backend()

        del b.channels[self.first(b)]["icon"]

        b.activity_limit = 0

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_ACTIVITY"
        )

        self.assertEqual(b.writes, [])

    def test_icon_appears_after_write(self):

        b = self.backend()

        uuid = self.first(b)

        del b.channels[uuid]["icon"]

        original_post = b.post

        def post(*args, **kwargs):

            result = original_post(*args, **kwargs)

            if len(b.writes) == 1:
                b.channels[uuid]["icon"] = "new-icon"

            return result

        b.post = post

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_RECOVERY"
        )

        self.assertEqual(len(b.writes), 1)

        b.baseline = json.loads(
            json.dumps(b.baseline)
        )

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_REVIEW"
        )

        self.assertEqual(len(b.writes), 1)

    def test_configured_icon_disappears(self):

        b = self.backend()

        uuid = self.first(b)

        b.channels[uuid]["icon"] = "custom-icon"

        original_post = b.post

        def post(*args, **kwargs):

            result = original_post(*args, **kwargs)

            if len(b.writes) == 1:
                del b.channels[uuid]["icon"]

            return result

        b.post = post

        status, _ = b.run()

        self.assertEqual(
            status,
            "DEFERRED_CHANNEL_METADATA_RECOVERY"
        )

        self.assertEqual(len(b.writes), 1)

    def test_configured_icon_preserved(self):

        b = self.backend()

        uuid = self.first(b)

        b.channels[uuid]["icon"] = "custom-icon"

        status, _ = b.run()

        self.assertEqual(status, "CHECK_KODI")

        self.assertEqual(
            b.channels[uuid]["icon"],
            "custom-icon"
        )

    def test_mandatory_field_missing(self):

        b = self.backend()

        uuid = self.first(b)

        del b.channels[uuid]["dvr_pre_time"]

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_invalid_icon_type(self):

        b = self.backend()

        b.channels[self.first(b)]["icon"] = []

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_missing_and_empty_icon_distinguished(self):

        b = self.backend()

        uuid = self.first(b)

        row = dict(b.channels[uuid])

        service = row["services"][0]

        mux = b.services[service]["multiplex_uuid"]

        identity = (
            service, mux,
            b.muxes[mux]["iptv_cuid"]
        )

        empty = module.fingerprint(row, identity)

        del row["icon"]

        missing = module.fingerprint(row, identity)

        self.assertNotEqual(empty, missing)


if __name__ == "__main__":
    unittest.main(verbosity=2)
