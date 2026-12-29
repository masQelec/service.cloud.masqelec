import copy
import fcntl
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from gaming_import import plan
from gaming_import_transfer import Rclone, execute, fingerprint


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.dest = self.root / "remote"
        self.state = self.root / "state"
        self.source.mkdir()
        self.dest.mkdir()
        self.rom = self.source / "Test game.gba"
        self.rom.write_bytes(b"synthetic test payload" * 100)
        self.final = self.dest / "roms/gba" / self.rom.name
        self.doc = plan(self.source, self.dest, "gba")

    def adapter(self):
        # Actual rclone, local backend only, no user config or credentials.
        return Rclone(self.dest, "/dev/null", binary=shutil.which("rclone") or "/usr/bin/rclone")

    def execute(self, remote=None, doc=None, authorized=True):
        doc = self.doc if doc is None else doc
        return execute(doc, fingerprint(doc), self.state, remote or self.adapter(),
                       authorized=authorized)

    def verify_final(self):
        self.assertEqual(self.rom.read_bytes(), self.final.read_bytes())
        self.assertTrue(self.rom.exists())

    def receipt(self):
        return json.loads((self.state / fingerprint(self.doc) / "receipt.json").read_bytes())

    def test_explicit_approval(self):
        with self.assertRaises(ValueError):
            self.execute(authorized=False)
        with self.assertRaises(ValueError):
            execute(self.doc, "0"*64, self.state, None, authorized=True)
        self.assertFalse(self.state.exists())

    def test_traversal_and_mapping(self):
        for destination in ("roms/gba/../other.gba", "roms/gba/%2e.gba",
                            "roms/gba/.hidden.gba", "roms/gba/different.gba"):
            doc = copy.deepcopy(self.doc)
            doc["files"][0]["destination"] = destination
            with self.assertRaises(ValueError):
                self.execute(doc=doc)
        self.assertFalse(self.state.exists())

    def test_review_cannot_be_forged(self):
        (self.source / "Test.cue").write_bytes(b"synthetic descriptor")
        doc = plan(self.source, self.dest, "gba")
        for row in doc["files"]:
            row["state"] = "NEW"
        with self.assertRaises(ValueError):
            self.execute(doc=doc)
        self.assertFalse(self.state.exists())

    def test_unqualified_remote_and_wrong_root(self):
        for remote in (Rclone("users_gaming_1:", "/dev/null"),
                       Rclone(self.source, "/dev/null"),
                       Rclone(self.dest, "/private/config")):
            with self.assertRaises(ValueError):
                self.execute(remote)
        self.assertFalse(self.state.exists())

    def test_conflict_case_in_planner(self):
        self.final.parent.mkdir(parents=True)
        self.final.with_name(self.final.name.upper()).write_bytes(b"existing")
        with self.assertRaises(ValueError):
            plan(self.source, self.dest, "gba")

    def test_dependency_identical_still_review(self):
        self.rom.unlink()
        (self.source / "test.cue").write_bytes(b"synthetic")
        self.final.parent.mkdir(parents=True)
        (self.final.parent / "test.cue").write_bytes(b"synthetic")
        self.assertEqual(plan(self.source, self.dest, "gba")["files"][0]["state"],
                         "REVIEW_DEPENDENCIES")

    def test_unsafe_source_name(self):
        (self.source / "bad%2f.gba").write_bytes(b"x")
        with self.assertRaises(ValueError):
            plan(self.source, self.dest, "gba")

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_real_copy_readback_idempotent(self):
        self.execute()
        self.verify_final()
        stamp = self.final.stat().st_mtime_ns
        receipt = self.execute()
        self.assertEqual(stamp, self.final.stat().st_mtime_ns)
        self.assertEqual(list(receipt["files"].values())[0]["status"], "VERIFIED")

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_interruption_after_stage(self):
        remote = self.adapter()
        promote = remote.promote
        remote.promote = lambda *_: (_ for _ in ()).throw(InterruptedError())
        with self.assertRaises(InterruptedError):
            self.execute(remote)
        self.assertFalse(self.final.exists())
        rec = list(self.receipt()["files"].values())[0]
        self.assertEqual(rec["status"], "RECOVERY_REQUIRED")
        self.assertTrue((self.dest / rec["staging"]).exists())
        remote.promote = promote
        remote.upload = lambda *_: self.fail("stage must be reused")
        self.execute(remote)
        self.verify_final()
        self.assertFalse((self.dest / rec["staging"]).exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_interruption_after_promotion(self):
        remote = self.adapter()
        promote = remote.promote
        def interrupted(*args):
            promote(*args)
            raise InterruptedError()
        remote.promote = interrupted
        with self.assertRaises(InterruptedError):
            self.execute(remote)
        self.verify_final()
        remote.upload = remote.promote = lambda *_: self.fail("already complete")
        self.execute(remote)

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_existing_different_preserved(self):
        self.final.parent.mkdir(parents=True)
        self.final.write_bytes(b"existing")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.final.read_bytes(), b"existing")

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_corrupted_stage_not_promoted(self):
        remote = self.adapter()
        def broken(_, staging):
            path = self.dest / staging
            path.parent.mkdir(parents=True)
            path.write_bytes(b"partial")
        remote.upload = broken
        with self.assertRaises(ValueError):
            self.execute(remote)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_source_mutation(self):
        self.rom.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_identical_disappeared(self):
        self.final.parent.mkdir(parents=True)
        self.final.write_bytes(self.rom.read_bytes())
        doc = plan(self.source, self.dest, "gba")
        self.final.unlink()
        with self.assertRaises(ValueError):
            self.execute(doc=doc)
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_remote_listing_error_is_not_absent(self):
        remote = self.adapter()
        run = remote.run
        def unavailable(command, *args):
            if command == "lsjson":
                raise OSError("simulated direct listing failure")
            return run(command, *args)
        remote.run = unavailable
        with self.assertRaises(OSError):
            self.execute(remote)
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_source_symlink_after_plan(self):
        self.rom.rename(self.root / "other.gba")
        self.rom.symlink_to(self.root / "other.gba")
        with self.assertRaises(OSError):
            self.execute()
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_lock_excludes_other_job(self):
        self.state.mkdir(mode=0o700)
        with (self.state / "import.lock").open("xb") as f:
            (self.state / "import.lock").chmod(0o600)
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.execute()
        self.assertFalse(self.final.exists())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_multiple_files_recovery(self):
        second = self.source / "Z.gba"
        second.write_bytes(b"second synthetic")
        self.doc = plan(self.source, self.dest, "gba")
        remote = self.adapter()
        upload = remote.upload
        calls = 0
        def interrupted(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise InterruptedError()
            upload(*args)
        remote.upload = interrupted
        with self.assertRaises(InterruptedError):
            self.execute(remote)
        self.verify_final()
        self.assertEqual(self.receipt()["files"]["roms/gba/" + self.rom.name]["status"], "VERIFIED")
        stamp = self.final.stat().st_mtime_ns
        remote.upload = upload
        self.execute(remote)
        self.assertEqual(self.final.stat().st_mtime_ns, stamp)
        self.assertEqual((self.final.parent / second.name).read_bytes(), second.read_bytes())

    @unittest.skipUnless(shutil.which("rclone"), "local rclone required")
    def test_remote_case_collision_after_plan(self):
        self.final.parent.mkdir(parents=True)
        other = self.final.with_name(self.final.name.upper())
        other.write_bytes(b"other")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(other.read_bytes(), b"other")
        self.assertFalse(self.final.exists())


if __name__ == "__main__":
    unittest.main()
