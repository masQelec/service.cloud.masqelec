import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import gaming_catalog as c
from lib import gaming_media_store as media
from lib import gaming_media_pins as pins


class MediaTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_large_private_document(self):
        path = self.root / "large.json"
        raw = b"x" * (2 * 1024 * 1024)
        path.write_bytes(raw)
        path.chmod(0o600)

        self.assertEqual(
            media.read_private_document(path, len(raw)),
            raw,
        )

        with self.assertRaises(ValueError):
            media.read_private_document(path, len(raw) - 1)

    def test_private_document_symlink_denied(self):
        path = self.root / "document"
        path.write_bytes(b"test")
        path.chmod(0o600)

        link = self.root / "link"
        link.symlink_to(path)

        with self.assertRaises(OSError):
            media.read_private_document(link, 1024)

    def test_media_identity_without_payload_read(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"Fixture"

        image = {
            "sha256": c.digest(raw),
            "type": "image/png",
            "bytes": len(raw),
        }

        root = self.root / "images"
        path = media.save(root, image, raw)

        data = {
            "games": {
                "test": {"images": {"cover": image}},
            },
        }

        receipt = {
            image["sha256"]: media.identity(path, image),
        }

        with patch.object(
            media, "read",
            side_effect=AssertionError("Payload read"),
        ):
            self.assertTrue(
                media.verify_generation(root, data, receipt)
            )

        path.write_bytes(raw[:-1] + b"X")

        self.assertFalse(
            media.verify_generation(root, data, receipt)
        )

    def test_media_symlink_denied(self):
        target = self.root / "target"
        target.write_bytes(b"test")
        target.chmod(0o644)

        link = self.root / "link"
        link.symlink_to(target)

        with self.assertRaises(ValueError):
            media.identity(link, {"bytes": 4})

    def test_pins_survive_restart(self):
        registry = pins.Pins(self.root)

        owner = {
            "session": "media-test",
            "boot_id": pins.BOOT.read_text().strip(),
            "pid": os.getpid(),
            "starttime": pins.process_start(os.getpid()),
        }

        first = registry.acquire(
            **owner,
            generation="a" * 64,
            verify=lambda _: "OK",
        )

        restarted = pins.Pins(self.root)

        self.assertEqual(restarted.reconcile(), 0)

        self.assertEqual(
            restarted.acquire(
                **owner,
                generation="a" * 64,
                verify=lambda _: "OK",
            ),
            first,
        )

        self.assertEqual(
            restarted.release(
                **owner,
                pin_id="b" * 64,
            )["result"],
            "BLOCKED",
        )

        self.assertEqual(
            restarted.release(
                **owner,
                pin_id=first["pin_id"],
            )["result"],
            "RELEASED",
        )

        self.assertEqual(restarted.load(), {})

    def test_ipc_rejects_forged_peer(self):
        request = {
            "version": pins.VERSION,
            "operation": "pin",
            "session": "media-test",
            "generation": "a" * 64,
            "boot_id": pins.BOOT.read_text().strip(),
            "pid": os.getpid(),
            "starttime": pins.process_start(os.getpid()),
        }

        for peer in (
            None,
            (os.getpid() + 1, 0, 0),
            (os.getpid(), 1000, 1000),
        ):
            self.assertEqual(
                pins.handle_request(
                    request, peer=peer,
                )["result"],
                "BLOCKED",
            )


if __name__ == "__main__":
    unittest.main()
