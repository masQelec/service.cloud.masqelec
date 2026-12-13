import json
import tempfile
import unittest
import importlib.util

from pathlib import Path
from unittest.mock import patch

from test_r42 import Backend, module

lab = Path(__file__).parent

spec = importlib.util.spec_from_file_location(
    "r42_native_candidate",
    lab / "pvr_native_playlist.py"
)

native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


class DurableRegression(unittest.TestCase):

    def backend(self, total=3):

        b = Backend(total)

        self.addCleanup(b.close)

        return b

    def test_protected_corruption_survives_restart(self):

        b = self.backend()

        b.corrupt_after = True

        first, _ = b.run()

        self.assertNotEqual(first, "CHECK_KODI")

        affected = b.writes[0]

        # Simulate loading the journal in a new interpreter.
        b.baseline = json.loads(json.dumps(b.baseline))

        b.corrupt_after = False

        second, _ = b.run()

        self.assertEqual(
            second, "DEFERRED_CHANNEL_METADATA_REVIEW"
        )

        self.assertEqual(len(b.writes), 1)

        self.assertEqual(
            b.channels[affected]["number"], 9999
        )

        print("DURABLE_PROTECTION_GAP=CLOSED", flush=True)

    def test_claim_before_failed_write(self):

        b = self.backend()

        b.fail_write = True

        first, _ = b.run()

        self.assertNotEqual(first, "CHECK_KODI")
        self.assertEqual(len(b.baseline), 1)
        self.assertEqual(b.writes, [])

        b.baseline = json.loads(json.dumps(b.baseline))

        b.fail_write = False

        second, _ = b.run()

        self.assertEqual(second, "CHECK_KODI")
        self.assertEqual(len(b.writes), 3)

    def test_applied_write_with_failed_response(self):

        b = self.backend()

        original_post = b.post

        def post(endpoint, form, timeout_s=15):

            original_post(endpoint, form, timeout_s)

            return False, 500, ""

        b.post = post

        first, _ = b.run()

        self.assertNotEqual(first, "CHECK_KODI")
        self.assertEqual(len(b.writes), 1)

        b.baseline = json.loads(json.dumps(b.baseline))
        b.post = original_post

        second, _ = b.run()

        self.assertEqual(second, "CHECK_KODI")
        self.assertEqual(len(b.writes), 3)
        self.assertEqual(len(set(b.writes)), 3)

    def test_missing_claim_blocks_write(self):

        b = self.backend()

        b.remember = lambda uuid, proof: None

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_corrupted_journal(self):

        b = self.backend()

        uuid = sorted(b.channels)[0]

        b.baseline[uuid] = {
            "before": "invalid",
            "after": "invalid",
        }

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(b.writes, [])

    def test_missing_channel_after_completed_write(self):

        b = self.backend()

        b.activity_limit = 1

        b.run()

        affected = b.writes[0]

        del b.channels[affected]

        b.activity_limit = None

        status, _ = b.run()

        self.assertNotEqual(status, "CHECK_KODI")
        self.assertEqual(len(b.writes), 1)

    def test_final_journal_verification(self):

        b = self.backend()

        status, _ = b.run()

        self.assertEqual(status, "CHECK_KODI")

        def verify():

            return module.verify_journal(
                b.get,
                b.playlist,
                b.network,
                b.target,
                b.baseline
            )

        self.assertTrue(verify())

        b.channels[b.writes[0]]["tags"] = [
            f"{9999:032x}"
        ]

        self.assertFalse(verify())

    def test_real_receipt_persistence(self):

        with tempfile.TemporaryDirectory() as folder:

            path = Path(folder) / "receipt.json"

            state = {"phase": "restart_attempted"}

            pending = []
            baseline = {}

            uuid = f"{100:032x}"

            proof = {
                "before": "a" * 64,
                "after": "b" * 64,
            }

            with patch.object(
                native, "pvr_channel_metadata", module
            ):

                native.remember_metadata(
                    path, state, pending,
                    baseline, uuid, proof
                )

                saved = native.read_private(
                    path,
                    max_bytes=native.MAX_METADATA_RECEIPT_BYTES
                )

                self.assertEqual(saved["metadata_pending"], [uuid])

                self.assertEqual(
                    saved["metadata_baseline"], baseline
                )

                self.assertEqual(
                    path.stat().st_mode & 0o077, 0
                )

                # Repeated claims must remain idempotent.
                native.remember_metadata(
                    path, state, pending,
                    baseline, uuid, proof
                )

                self.assertEqual(len(pending), 1)

                with self.assertRaises(ValueError):

                    native.remember_metadata(
                        path, state, pending,
                        baseline, uuid,
                        {
                            "before": "c" * 64,
                            "after": "b" * 64
                        }
                    )

    def test_failed_receipt_write(self):

        pending = []
        baseline = {}

        with patch.object(
            native, "pvr_channel_metadata", module
        ), patch.object(
            native, "write_receipt",
            side_effect=OSError("test failure")
        ):

            with self.assertRaises(OSError):

                native.remember_metadata(
                    Path("/unused"),
                    {"phase": "restart_attempted"},
                    pending,
                    baseline,
                    f"{100:032x}",
                    {
                        "before": "a" * 64,
                        "after": "b" * 64
                    }
                )

        self.assertEqual(pending, [])
        self.assertEqual(baseline, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
