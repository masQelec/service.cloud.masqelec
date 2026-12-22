import os
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c
from lib import gaming_navigation as nav
from lib import gaming_media_pins as pins
from lib import gaming_media_store as media
from lib import gaming_ipc as ipc

import test_gaming_navigation as fixtures


class MediaIntegrationTests(unittest.TestCase):

    setUp = fixtures.NavigationTests.setUp
    local_images = staticmethod(fixtures.NavigationTests.local_images)
    inventory = staticmethod(fixtures.NavigationTests.inventory)

    def test_signed_generation_pin_and_release(self):
        path = "roms/gba/A.gba"

        raw = b"\x89PNG\r\n\x1a\n" + b"Fixture"

        image = {
            "sha256": c.digest(raw),
            "type": "image/png",
            "bytes": len(raw),
        }

        data = self.inventory(
            [path],
            {path: {"media": {"cover": image}}},
        )

        self.remote.files[c.media_path(image)] = raw

        self.master.publish(self.remote, data)

        view = self.master.read()
        generation = view["manifest"]["generation"]

        owner = {
            "version": pins.VERSION,
            "session": "integration-test",
            "boot_id": pins.BOOT.read_text().strip(),
            "pid": os.getpid(),
            "starttime": pins.process_start(os.getpid()),
        }

        peer = (os.getpid(), 0, 0)

        dispatcher = ipc.native_dispatcher("2.3.43")

        self.assertIn(
            pins.VERSION,
            dispatcher.capabilities()["protocols"],
        )

        def dispatch(request):
            envelope = {
                "transport": ipc.VERSION,
                "id": "media-test",
                "protocol": pins.VERSION,
                "request": request,
            }

            result, _ = dispatcher.handle(
                envelope, True, peer=peer,
            )

            return result["response"]

        with patch.object(nav, "PROFILE", self.master.root):

            request = {
                **owner,
                "operation": "pin",
                "generation": generation,
            }

            with patch.object(
                media, "read",
                side_effect=AssertionError("Unexpected payload read"),
            ):
                acquired = dispatch(request)

            self.assertEqual(acquired["result"], "OK")

            self.assertEqual(
                acquired["media_root"],
                "/run/masqelec-retro-media",
            )

            self.assertEqual(dispatch(request), acquired)

            self.assertEqual(
                dispatch({
                    **request,
                    "session": "stale-test",
                    "generation": "f" * 64,
                })["result"],
                "STALE",
            )

            self.assertEqual(
                dispatch({
                    **request,
                    "pid": os.getpid() + 1,
                })["result"],
                "BLOCKED",
            )

            obj = media.object_path(
                self.master.image_root(),
                image["sha256"],
            )

            obj.write_bytes(raw[:-1] + b"X")

            self.assertEqual(
                dispatch({
                    **request,
                    "session": "tampered-test",
                })["result"],
                "NOT_READY",
            )

            release = {
                **owner,
                "operation": "release",
                "pin_id": acquired["pin_id"],
            }

            self.assertEqual(
                dispatch(release)["result"],
                "RELEASED",
            )

            self.assertEqual(
                dispatch(release)["result"],
                "RELEASED",
            )

            self.assertEqual(
                self.master.media_pins().load(),
                {},
            )


if __name__ == "__main__":
    unittest.main()
