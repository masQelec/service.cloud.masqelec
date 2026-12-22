"""Gaming-only Personal and Business OneDrive compatibility."""
import unittest

from lib import gaming_slot3_runtime as slot
from lib import gaming_storage as storage
from lib import rclone_token_policy as policy

from test_r46_runtime import ACCOUNT, MEDIA
from test_gaming_slot3_delivery import (
    Slot3DeliveryTests as DeliveryFixture,
    PROFILE,
)
from test_gaming_storage import account, keys
from test_rclone_two_mount_config_split import fixture


def business(raw):
    return raw.replace(
        b"drive_type = personal",
        b"drive_type = business",
    )


class GamingBusinessTests(unittest.TestCase):

    def test_unified_business_profile(self):
        personal = slot.fingerprint(ACCOUNT, MEDIA)
        enterprise = slot.fingerprint(business(ACCOUNT), MEDIA)

        self.assertNotEqual(personal, enterprise)

    def test_business_token_rotation_preserves_identity(self):
        raw = business(ACCOUNT)
        rotated = raw.replace(
            b'"refresh_token": "fixture"',
            b'"refresh_token": "rotated"',
        )

        self.assertEqual(
            slot.fingerprint(raw, MEDIA),
            slot.fingerprint(rotated, MEDIA),
        )

    def test_business_cannot_overlap_multimedia(self):
        raw = business(ACCOUNT).replace(
            b"drive_id = gaming",
            b"drive_id = m1",
        )

        with self.assertRaises(ValueError):
            slot.fingerprint(raw, MEDIA)

    def test_unsupported_drive_type_rejected(self):
        raw = ACCOUNT.replace(
            b"drive_type = personal",
            b"drive_type = documentLibrary",
        )

        with self.assertRaises(ValueError):
            slot.fingerprint(raw, MEDIA)

        legacy = account().replace(
            b"drive_type = personal",
            b"drive_type = documentLibrary",
        )

        with self.assertRaises(ValueError):
            policy.validate_gaming_account(legacy)

    def test_business_crypt_layout_preserved(self):
        raw = business(ACCOUNT)

        with self.assertRaises(ValueError):
            slot.fingerprint(
                raw.replace(
                    b"remote = gaming_1:",
                    b"remote = media:",
                ),
                MEDIA,
            )

    def test_legacy_business_account(self):
        raw = business(account())

        self.assertEqual(
            policy.validate_gaming_account(raw),
            "synthetic-gaming",
        )

    def test_business_storage_preparation(self):
        _, media = fixture()

        raw, crypt = storage.prepare_account(
            business(account()),
            media,
            crypt=keys(),
        )

        self.assertEqual(crypt, keys())
        self.assertEqual(
            policy.sections(raw)["gaming"]["drive_type"],
            "business",
        )

    def test_master_business_is_opt_in(self):
        full, _ = fixture()
        raw = full + business(account())

        self.assertEqual(
            len(policy.validate_master_layout(
                raw, allow_gaming=True
            )),
            5,
        )

        with self.assertRaises(ValueError):
            policy.validate_master_layout(raw)

    def test_business_delivery(self):
        helper = DeliveryFixture()
        boxed = helper.seal(profile=business(PROFILE))

        self.assertTrue(boxed)

    def test_business_delivery_rejects_write_scope(self):
        helper = DeliveryFixture()
        raw = business(PROFILE).replace(
            b"Files.Read ",
            b"Files.ReadWrite ",
        )

        with self.assertRaises(ValueError):
            helper.seal(profile=raw)

    def test_cross_drive_type_token_recovery_rejected(self):
        old = account()
        new = business(old).replace(
            b'"synthetic"',
            b'"rotated"',
        )

        with self.assertRaises(ValueError):
            policy.tokens_from_master(
                old, new, ["gaming"]
            )


if __name__ == "__main__":
    unittest.main()
