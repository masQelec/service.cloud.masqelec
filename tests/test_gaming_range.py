import errno
import hashlib
from io import BytesIO
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from lib import backend_owner, gaming, gaming_catalog as catalog, quiesce
from lib.gaming_inventory import RemoteProof
from lib.gaming_range_backend import CacheProfile, DaemonRangeAdapter, read_only_gaming
from lib.gaming_ranges import (BLOCKED, MIN_CHUNK, PROOF_BYTES, VERSION, BlockProofs, RangeIntegrity,
                               RangeReader, RangeSessions, RangeWork, build_integrity, evidence_state)
from lib.gaming_resources import Resource

import test_gaming_catalog_v2 as prior


CONTENT = b"A" * MIN_CHUNK + b"B" * MIN_CHUNK + b"END"
RESOURCE = Resource("roms/nes/a.nes", len(CONTENT), hashlib.sha256(CONTENT).hexdigest())
PROOF = RemoteProof("present", RESOURCE.size, RESOURCE.sha256)


@unittest.skipUnless(prior.find_spec("jsonschema") and prior.shutil.which("openssl"), "lab signing tools")
class RangeCatalogTests(unittest.TestCase):
    setUpClass = classmethod(prior.CatalogV2Tests.setUpClass.__func__)
    prepare = prior.CatalogV2Tests.prepare
    sign = prior.CatalogV2Tests.sign
    push = prior.CatalogV2Tests.push

    def setUp(self):
        prior.CatalogV2Tests.setUp(self)
        manifest, objects = self.artifacts[1]
        package = manifest["systems"]["nes"]["package"]
        with zipfile.ZipFile(BytesIO(objects[package["path"]])) as archive:
            self.platform = catalog.decode(archive.read("catalog.json"))
        self.key = self.platform["games"]["a"]["launch"]["primary"]
        self.entry = self.platform["resources"][self.key]
        self.entry.update(path=RESOURCE.path, bytes=RESOURCE.size, sha256=RESOURCE.sha256, strategy="REMOTE_READ",
                          range_integrity=build_integrity(BytesIO(CONTENT), RESOURCE, PROOF, chunk_bytes=MIN_CHUNK))
        self.mount = self.home / "mount"
        self.path = self.mount / RESOURCE.path
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(CONTENT)
        self.root = self.home / "run"
        self.policy = backend_owner.schedule_path(self.home)
        backend_owner.select(self.policy, backend_owner.DAEMON, self.root)
        self.fits = True
        self.sessions = RangeSessions(self.mount, read_only_mount=Path.is_dir,
                                      has_reserve=lambda: self.fits, max_resources=8)

    def publish_selection(self):
        manifest, objects = self.artifacts[1]
        package = manifest["systems"]["nes"]["package"]
        data = catalog.build_zip(self.platform)
        package.update(bytes=len(data), sha256=catalog.digest(data))
        objects[package["path"]] = data
        self.push(1)
        self.client.sync(self.remote)
        self.remote.reads.clear()
        return dict(boot="boot", session="one", generation=self.client.state()["active"])

    def test_v1_bridge_checks_exact_resources_before_opening(self):
        identity = dict(self.publish_selection(),
                        boot="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        session="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            with patch("lib.gaming_ranges.open_resource") as opening:
                for resources in ([], ["unrelated"], [self.key, "unrelated"], [self.key, self.key]):
                    with self.assertRaises(ValueError):
                        adapter.prepare_v1(VERSION, self.client, **identity, system="nes",
                                           game_id="a", resource_ids=resources)
                with self.assertRaises(ValueError):
                    adapter.prepare_v1(VERSION, self.client, **dict(identity, generation="0"*64),
                                       system="nes", game_id="a", resource_ids=[self.key])
                opening.assert_not_called()
            self.assertIsNone(self.sessions.session)
            self.assertEqual([], self.remote.reads)

    def test_v1_bridge_authenticates_initial_content_and_releases_on_failure(self):
        identity = dict(self.publish_selection(),
                        boot="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        session="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            args = dict(identity, system="nes", game_id="a", resource_ids=[self.key])
            self.path.write_bytes(b"X" + CONTENT[1:])
            with self.assertRaisesRegex(ValueError, BLOCKED):
                adapter.prepare_v1(VERSION, self.client, **args)
            self.assertIsNone(self.sessions.session)
            self.assertEqual({}, self.sessions.readers)
            self.assertTrue(quiesce.drained(self.root))
            self.path.write_bytes(CONTENT)
            self.assertEqual(adapter.prepare_v1(VERSION, self.client, **args), (self.key,))
            self.assertEqual(adapter.read(VERSION, **identity, resource_id=self.key, offset=0, count=2),
                             b"AA")
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))
            self.assertEqual([], self.remote.reads)

    def test_v1_bridge_releases_if_draining_begins_during_preparation(self):
        identity = dict(self.publish_selection(),
                        boot="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        session="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            with patch.object(adapter, "_mode", side_effect=["NORMAL", "DRAINING"]):
                with self.assertRaisesRegex(ValueError, BLOCKED):
                    adapter.prepare_v1(VERSION, self.client, **identity, system="nes",
                                       game_id="a", resource_ids=[self.key])
            self.assertIsNone(self.sessions.session)
            self.assertEqual({}, self.sessions.readers)
            self.assertTrue(quiesce.drained(self.root))

    def _reservation_identity(self):
        return dict(self.publish_selection(),
                    boot="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    session="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")

    def _reservation_command(self, identity, op, **args):
        bootfile = self.home / "reservation-boot"
        bootfile.write_text(identity["boot"])
        return gaming.command(dict(version=1, operation=op, boot_id=identity["boot"],
                                   session_id=identity["session"], **args),
                              root=self.root, boot=bootfile, instance=lambda: "a"*32)

    def test_v1_reservation_uses_real_drain_and_cancel_never_ready(self):
        identity = self._reservation_identity()
        with backend_owner.daemon(self.policy, self.root) as owner, quiesce.service(self.root):
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            adapter.prepare_v1(VERSION, self.client, **identity, system="nes", game_id="a",
                               resource_ids=[self.key])
            self.assertEqual(adapter.reserve_v1(VERSION, **identity), "DRAINING")
            self.assertTrue(quiesce.closed(self.root))
            with self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    pass
            for op in ("status", "confirm_gaming"):
                result = self._reservation_command(identity, op)
                self.assertEqual((result["result"], result["reason"]), ("BLOCKED", BLOCKED))
            self.assertEqual(adapter.read(VERSION, **identity, resource_id=self.key, offset=0, count=2),
                             b"AA")
            self.assertFalse(adapter.release(VERSION, **identity, consumer_exited=True))
            self.assertEqual(self._reservation_command(identity, "cancel")["result"], "CANCELLED")
            with self.assertRaises(ValueError):
                adapter.read(VERSION, **identity, resource_id=self.key, offset=0, count=2)
            self.assertFalse(adapter.release(VERSION, **identity, consumer_exited=False))
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))
            self.assertTrue(quiesce.drained(self.root))
            self.assertFalse(quiesce.closed(self.root))

    def test_v1_reservation_rechecks_generation_work_and_kodi(self):
        identity = self._reservation_identity()
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            adapter.prepare_v1(VERSION, self.client, **identity, system="nes", game_id="a",
                               resource_ids=[self.key])
            with self.assertRaises(ValueError):
                adapter.reserve_v1(VERSION, **identity)
            with quiesce.service(self.root):
                with quiesce.operation(self.root, worker="catalog_sync"):
                    with self.assertRaises(ValueError):
                        adapter.reserve_v1(VERSION, **identity)
                with patch.object(self.client, "state", return_value={"active": "0"*64}):
                    with self.assertRaises(ValueError):
                        adapter.reserve_v1(VERSION, **identity)
                self.assertIsNone(quiesce.read_state(self.root, gaming.SESSION))
                self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))

    def test_v1_reservation_does_not_restore_authority_after_owner_exit(self):
        identity = self._reservation_identity()
        with backend_owner.daemon(self.policy, self.root) as owner, quiesce.service(self.root):
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot=identity["boot"])
            adapter.prepare_v1(VERSION, self.client, **identity, system="nes", game_id="a",
                               resource_ids=[self.key])
            adapter.reserve_v1(VERSION, **identity)
        # Model process loss: descriptors close, durable v1 reservation stays.
        self.sessions.release(**identity, consumer_exited=True)
        with backend_owner.daemon(self.policy, self.root) as new_owner:
            fresh = DaemonRangeAdapter(self.sessions, owner=new_owner, boot=identity["boot"])
            with self.assertRaises(ValueError):
                fresh.reserve_v1(VERSION, **identity)
            self.assertEqual(self._reservation_command(identity, "confirm_gaming")["reason"], BLOCKED)
            self.assertEqual(self._reservation_command(identity, "cancel")["result"], "CANCELLED")
        self.assertFalse(quiesce.closed(self.root))

    def test_signed_random_read_and_no_provider_catalog_access(self):
        identity = self.publish_selection()
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot="boot")
            self.assertEqual(adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a"),
                             (self.key,))
            quiesce.write_state(self.root, gaming.SESSION, {"boot_id": "boot", "mode": "GAMING"})
            self.assertEqual(adapter.read(VERSION, **identity, resource_id=self.key, offset=MIN_CHUNK-2, count=4),
                             b"AABB")
            self.assertEqual(adapter.read(VERSION, **identity, resource_id=self.key, offset=RESOURCE.size-3, count=8),
                             b"END")
            self.assertEqual([], self.remote.reads)
            with self.assertRaisesRegex(ValueError, BLOCKED):
                adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a")
            self.assertFalse(adapter.release(VERSION, **identity, consumer_exited=False))
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))
        self.assertFalse(adapter.release(VERSION, **identity, consumer_exited=True))

    def test_offline_retry_tamper_reserve_and_generation(self):
        identity = self.publish_selection()
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot="boot")
            with self.assertRaisesRegex(ValueError, BLOCKED):
                adapter.prepare("gaming-v1", self.client, **identity, system="nes", game_id="a")
            adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a")
            request = dict(identity, resource_id=self.key, offset=0, count=2)
            with patch("lib.gaming_ranges.os.preadv", side_effect=OSError(errno.EIO, "offline")):
                with self.assertRaises(OSError):
                    adapter.read(VERSION, **request)
            self.assertEqual(adapter.read(VERSION, **request), b"AA")
            for overrides in ({"boot": "other"}, {"generation": "0"*64}, {"resource_id": "not-admitted"}):
                with self.assertRaisesRegex(ValueError, BLOCKED):
                    adapter.read(VERSION, **dict(request, **overrides))
            self.fits = False
            with self.assertRaisesRegex(ValueError, BLOCKED):
                adapter.read(VERSION, **request)
            self.fits = True
            with self.path.open("r+b") as output:
                output.write(b"X")
            with self.assertRaisesRegex(ValueError, BLOCKED):
                adapter.read(VERSION, **request)
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))

    def test_catalogue_and_owner_start_without_gaming_mount(self):
        identity = self.publish_selection()
        self.remote.fail_path = catalog.MANIFEST
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot="boot")
            with patch.object(self.sessions, "read_only_mount", return_value=False):
                self.assertIn("a", self.client.local_view()["nes"]["games"])
                with self.assertRaisesRegex(ValueError, BLOCKED):
                    adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a")
                self.assertEqual(self.remote.reads, [])
            self.assertEqual(adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a"),
                             (self.key,))
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))

    def test_admission_rejects_bad_block_map_and_symlink(self):
        good = self.entry["range_integrity"]["digests"]
        self.entry["range_integrity"]["digests"] = good[:-1]
        with self.assertRaisesRegex(ValueError, BLOCKED):
            self.contract.catalog(catalog.encode(self.platform), "nes", 1)
        self.entry["range_integrity"]["digests"] = good
        identity = self.publish_selection()
        self.path.unlink()
        self.path.symlink_to(self.home / "elsewhere")
        with backend_owner.daemon(self.policy, self.root) as owner:
            adapter = DaemonRangeAdapter(self.sessions, owner=owner, boot="boot")
            with self.assertRaises(OSError):
                adapter.prepare(VERSION, self.client, **identity, system="nes", game_id="a")
        self.assertIsNone(self.sessions.session)
        self.assertEqual(self.sessions.readers, {})


class RangeRulesTests(unittest.TestCase):
    def test_proof_reuse_compares_full_fresh_block_and_is_bounded(self):
        chunks = PROOF_BYTES // MIN_CHUNK + 2
        data = b"".join(bytes([index]) * MIN_CHUNK for index in range(chunks))
        resource = Resource("roms/nes/test.nes", len(data), hashlib.sha256(data).hexdigest())
        descriptor = build_integrity(BytesIO(data), resource, RemoteProof("present", resource.size, resource.sha256),
                                     chunk_bytes=MIN_CHUNK)
        integrity = RangeIntegrity.parse(resource, descriptor)
        proofs, work = BlockProofs(), RangeWork()
        with tempfile.TemporaryFile() as backing:
            backing.write(data)
            backing.flush()
            reader = RangeReader(os.dup(backing.fileno()), resource, integrity, proofs=proofs, work=work)
            try:
                preadv = os.preadv
                def short_read(fd, buffers, offset):
                    return preadv(fd, [buffers[0][:8192]], offset)
                with patch("lib.gaming_ranges.os.preadv", side_effect=short_read):
                    self.assertEqual(reader.pread(0, 7), data[:7])
                self.assertEqual(reader.pread(1, 7), data[1:8])
                self.assertEqual((work.sha_checks, work.proof_matches), (1, 1))
                backing.seek(MIN_CHUNK - 1)
                backing.write(b"X")
                backing.flush()
                with self.assertRaisesRegex(ValueError, BLOCKED):
                    reader.pread(1, 7)
                for index in range(1, chunks):
                    self.assertEqual(reader.pread(index * MIN_CHUNK, 1), bytes([index]))
                self.assertLessEqual(proofs.bytes, PROOF_BYTES)
                self.assertNotIn(integrity.digests[0], proofs.items)
            finally:
                reader.close()

    def test_inventory_evidence_and_signed_chunk_provenance(self):
        size = RESOURCE.size
        self.assertEqual(evidence_state(size), "INVENTORIED")
        self.assertEqual(evidence_state(size, RESOURCE), "LOCAL_HASH")
        self.assertEqual(evidence_state(size, remote=PROOF), "REMOTE_CORRESPONDENCE")
        self.assertEqual(evidence_state(size, RESOURCE, PROOF), "VERIFIED")
        self.assertEqual(evidence_state(size, RESOURCE, RemoteProof("present", size, "0"*64)), "PENDING")
        self.assertEqual(evidence_state(size, excluded=True), "EXCLUDED")
        for data, proof in ((CONTENT, None), (b"x" + CONTENT[1:], PROOF), (CONTENT[:-1], PROOF)):
            with self.assertRaisesRegex(ValueError, BLOCKED):
                build_integrity(BytesIO(data), RESOURCE, proof)

    def test_profile_and_exact_read_only_mount(self):
        mount = Path("/run/gaming")
        ro = "36 24 0:32 / /run/gaming ro,nosuid - fuse.rclone gaming_crypt: rw\n"
        self.assertTrue(read_only_gaming(mount, ro))
        for bad in (ro.replace(" ro,", " rw,"), ro + ro, ro.replace("gaming_crypt:", "media:"),
                    ro.replace(" / /run/gaming", " /other /run/gaming")):
            self.assertFalse(read_only_gaming(mount, bad))
        with tempfile.TemporaryDirectory() as folder:
            profile = CacheProfile(Path(folder), 2**21, 4096)
            with patch("lib.gaming_range_backend.os.statvfs",
                       return_value=SimpleNamespace(f_bavail=1, f_frsize=4096)):
                self.assertFalse(profile.available())
            command = profile.command("/opt/gaming/rclone", mount, "/run/gaming-reader.conf")
            for flag in ("--read-only", "--vfs-read-ahead", "--vfs-cache-min-free-space"):
                self.assertIn(flag, command)
            tuned = CacheProfile(Path(folder), 2**21, 4096, chunk_bytes=512*1024,
                                 buffer_bytes=256*1024, ahead_bytes=0, chunk_limit_bytes=2**20,
                                 handle_cache_seconds=0)
            tuned_command = tuned.command("/opt/gaming/rclone", mount, "/run/gaming-reader.conf")
            for flag, value in (("--vfs-read-ahead", "0"), ("--vfs-read-chunk-size-limit", "1048576"),
                                ("--vfs-handle-caching", "0s")):
                self.assertEqual(tuned_command[tuned_command.index(flag) + 1], value)
            with self.assertRaises(ValueError):
                profile.command("/usr/bin/rclone", mount, "/run/gaming-reader.conf")
