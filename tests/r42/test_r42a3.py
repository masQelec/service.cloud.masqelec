import unittest

from test_r42 import Backend


class ConcurrentRegression(unittest.TestCase):

    def backend(self, total=120):

        backend = Backend(total)

        self.addCleanup(backend.close)

        return backend

    def test_duplicate_before_first_write(self):

        b = self.backend()

        original_get = b.get
        injected = False

        def get(endpoint, query=None, timeout_s=10):

            nonlocal injected

            if endpoint == "idnode/load" and not injected:

                injected = True

                uuid = sorted(b.channels)[0]

                extra = dict(b.channels[uuid])

                extra["uuid"] = f"{99999:032x}"
                extra["bouquet"] = ""

                b.channels[extra["uuid"]] = extra

            return original_get(
                endpoint, query, timeout_s
            )

        b.get = get

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 0)

    def test_duplicate_after_first_write(self):

        b = self.backend()

        original_post = b.post

        def post(endpoint, form, timeout_s=15):

            result = original_post(
                endpoint, form, timeout_s
            )

            if len(b.writes) == 1:

                uuid = b.writes[0]

                extra = dict(b.channels[uuid])

                extra["uuid"] = f"{99999:032x}"
                extra["bouquet"] = ""

                b.channels[extra["uuid"]] = extra

            return result

        b.post = post

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 1)

    def test_duplicate_service_after_write(self):

        b = self.backend()

        original_post = b.post

        def post(endpoint, form, timeout_s=15):

            result = original_post(
                endpoint, form, timeout_s
            )

            if len(b.writes) == 1:

                channel = b.channels[b.writes[0]]

                service = b.services[
                    channel["services"][0]
                ]

                extra = dict(service)
                extra["uuid"] = f"{99998:032x}"

                b.services[extra["uuid"]] = extra

            return result

        b.post = post

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 1)

    def test_previous_batch_protected_field_changed(self):

        b = self.backend()

        original_post = b.post

        def post(endpoint, form, timeout_s=15):

            result = original_post(
                endpoint, form, timeout_s
            )

            if len(b.writes) == 51:

                first = b.writes[0]

                b.channels[first]["number"] = 9999

            return result

        b.post = post

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertLessEqual(len(b.writes), 100)

    def test_new_candidate_during_last_batch(self):

        b = self.backend(total=120)

        first = sorted(b.channels)[0]

        row = b.channels[first]

        service = b.services[row["services"][0]]
        mux = b.muxes[service["multiplex_uuid"]]

        row["name"] = mux["iptv_sname"]
        row["autoname"] = False

        original_post = b.post

        def post(endpoint, form, timeout_s=15):

            result = original_post(
                endpoint, form, timeout_s
            )

            if len(b.writes) == 119:
                b.channels[first]["name"] = "Changed"

            return result

        b.post = post

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")

    def test_projected_grid_incomplete(self):

        b = self.backend()

        original_get = b.get

        def get(endpoint, query=None, timeout_s=10):

            ok, code, data, message = original_get(
                endpoint, query, timeout_s
            )

            if (
                endpoint == "channel/grid"
                and query
                and query.get("list") == "services"
            ):

                data["entries"] = data["entries"][:-1]

            return ok, code, data, message

        b.get = get

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
