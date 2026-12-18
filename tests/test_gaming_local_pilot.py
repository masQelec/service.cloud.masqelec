import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from lib import gaming, gaming_local_pilot as local, quiesce


class V1LocalPilotTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.boot = self.root / "boot"
        self.boot.write_text(str(uuid4()))
        self.session = str(uuid4())
        self.pilot = local.Pilot(self.root, self.boot.read_text())
        self.lease = self.pilot.lease_folder(self.session)
        self.lease.mkdir(mode=0o700, parents=True)
        self.lease.parent.chmod(0o700)
        self.pilot.catalog_root.mkdir(mode=0o700)
        self.commit_generation(local.GENERATION)
        self.source = [1, 2, local.ROM.size, 4, 5]
        for name, changes in (("snapshot", {"side_effect": lambda: self.source}),
                              ("retire", {})):
            patcher = patch.object(self.pilot, name, **changes)
            patcher.start()
            self.addCleanup(patcher.stop)
        quiesce.write_state(self.lease, "r48.json", {
            "boot": self.boot.read_text(), "session": self.session, "generation": local.GENERATION,
            "resource": local.RESOURCE_ID, "source": self.source,
        })

    def commit_generation(self, generation):
        quiesce.write_state(self.pilot.catalog_root, "state.json",
                            {"active": generation, "accepted": generation, "previous": None})

    def call(self, operation, *, recovered=None, pilot=True, **fields):
        request = {"version": 1, "boot_id": self.boot.read_text(),
                   "operation": operation, **fields}
        if operation != "capabilities":
            request["session_id"] = self.session
        return gaming.command(request, root=self.root, boot=self.boot,
                              pilot=self.pilot if pilot else None,
                              instance=lambda: "old-kodi", safe=lambda: recovered)

    def prepare(self, **kw):
        return self.call("prepare_gaming", source="CLOUD",
                         resources=kw.pop("resources", [local.RESOURCE_ID]), **kw)

    def test_confirm_revalidates_exact_generation_and_source(self):
        self.assertIn("CLOUD", self.call("capabilities")["sources"])
        self.assertNotIn("CLOUD", self.call("capabilities", pilot=False)["sources"])
        with quiesce.service(self.root):
            self.assertEqual(self.prepare(pilot=False)["reason"], "CLOUD_RESOURCE_UNVERIFIED")
            self.assertEqual(self.prepare(resources=["foreign"])["reason"], "CLOUD_RESOURCE_UNVERIFIED")
            self.assertIsNone(quiesce.read_state(self.root, gaming.SESSION))
            self.assertEqual(self.prepare()["result"], "READY")
            self.commit_generation("f" * 64)
            self.assertEqual(self.call("confirm_gaming")["reason"], "CLOUD_RESOURCE_UNVERIFIED")
            self.commit_generation(local.GENERATION)
            self.source = [1, 3, local.ROM.size, 4, 5]
            self.assertEqual(self.call("confirm_gaming")["reason"], "CLOUD_RESOURCE_UNVERIFIED")
        self.pilot.retire.assert_not_called()

    def test_release_holds_pins_until_new_kodi_and_empty_cgroup_proof(self):
        with quiesce.service(self.root):
            self.assertEqual(self.prepare()["result"], "READY")
            self.assertEqual(self.call("confirm_gaming")["result"], "CONFIRMED")
            for proof in (None, "old-kodi"):
                self.assertEqual(self.call("release", recovered=proof)["reason"], "RECOVERY_UNVERIFIED")
            self.pilot.retire.assert_not_called()
            self.assertEqual(self.call("release", recovered="new-kodi")["result"], "RELEASED")
            self.assertEqual(self.call("release", recovered="new-kodi")["result"], "RELEASED")
            self.pilot.retire.assert_called_once_with(self.session)

    def test_cancel_checks_proof_even_before_confirmation(self):
        with quiesce.service(self.root):
            self.assertEqual(self.prepare()["result"], "READY")
            self.assertEqual(self.call("cancel")["reason"], "RECOVERY_UNVERIFIED")
            self.pilot.retire.assert_not_called()
            self.assertEqual(self.call("cancel", recovered="old-kodi")["result"], "CANCELLED")
            self.pilot.retire.assert_called_once_with(self.session)
        self.assertEqual(quiesce.read_state(self.root, gaming.SESSION)["mode"], "NORMAL")

    def test_pilot_needs_the_local_boot_permit_and_pinned_catalog(self):
        boot = self.boot.read_text()
        key = self.root / "public.pem"
        key.write_bytes(b"fixture key")
        key.chmod(0o600)
        with (patch.object(local.runtime, "qualified_ng", return_value=True),
              patch.object(local, "KEY_SHA256", hashlib.sha256(key.read_bytes()).hexdigest())):
            self.assertIsNone(local.configured(boot, self.root))
            quiesce.write_state(self.root, "enable.json", {"boot": boot, "generation": local.GENERATION})
            self.assertIsInstance(local.configured(boot, self.root), local.Pilot)
            self.assertIsNone(local.configured(str(uuid4()), self.root))
            self.commit_generation("f" * 64)
            self.assertIsNone(local.configured(boot, self.root))
            self.commit_generation(local.GENERATION)
            key.write_bytes(b"replacement key")
            self.assertIsNone(local.configured(boot, self.root))

    def test_interrupted_retirement_blocks_handoff_and_retries(self):
        with quiesce.service(self.root):
            self.assertEqual(self.prepare()["result"], "READY")
            self.assertEqual(self.call("confirm_gaming")["result"], "CONFIRMED")
            self.pilot.retire.side_effect = OSError("interrupted")
            with self.assertRaises(OSError):
                self.call("release", recovered="new-kodi")
            self.assertEqual(self.call("status")["reason"], "RETIREMENT_PENDING")
            self.pilot.retire.side_effect = None
            result = self.call("release", recovered="new-kodi")
            self.assertEqual((result["result"], result["mode"]), ("RELEASED", "NORMAL"))
