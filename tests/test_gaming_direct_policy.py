"""Private content launch contract: synthetic files only, no proprietary ROM/BIOS."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from base64 import b64encode
from unittest.mock import Mock, patch

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_direct_policy as p
from lib import gaming_remote_direct as direct, gaming_mixed as mixed, quiesce as q


class DirectPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mount = self.root / "mount"
        self.mount.mkdir()
        self.profile = self.root / "profile"
        self.profile.mkdir(mode=0o700)
        self.directory = self.profile / nav.DIRECTORY
        self.directory.mkdir(mode=0o700)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.key = self.root / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(self.key)], check=True)
        public = subprocess.check_output(["openssl", "pkey", "-in", str(self.key), "-pubout"])
        patcher = patch.object(nav, "navigation_key", return_value=public)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.worker = object.__new__(direct.Direct)
        self.worker.mount = self.mount
        self.worker.root = self.runtime
        self.worker.profile = self.profile
        self.worker.boot = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        self.session = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        self.worker.interface = Mock()
        self.worker.online = Mock(return_value={"route": "AVAILABLE"})
        self.worker.clock = Mock(return_value=100.0)
        self.worker.probe = Mock(return_value=("EXITED", ""))
        self.worker.storage = Mock(return_value="UNVERIFIED")
        fd = os.open(self.mount, os.O_PATH | os.O_DIRECTORY)
        try:
            self.mount_id = self.worker.mount_id(fd)
        finally:
            os.close(fd)
        self.worker.receipts = Mock(return_value=[{"id": self.mount_id}, {"id": self.mount_id}])

    def file(self, path, raw=b"synthetic"):
        dest = self.mount / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return path

    def sign(self, body):
        message = self.root / "message"
        message.write_bytes(p.signed_bytes(body))
        signature = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey",
                                             str(self.key), "-in", str(message)])
        return c.encode({"body": body, "signature": b64encode(signature).decode()})

    def spec(self, system, primary, deps=(), romset=None):
        return {"system": system, "romset": romset, "primary": primary,
                "dependencies": [{"path": path, "kind": kind} for path, kind in deps]}

    def setup_launch(self, spec):
        body = p.build_body(self.mount, [spec], 1)
        p.activate(self.directory, self.sign(body))
        primary = spec["primary"]
        gid = nav.game_id(primary)
        entry = body["games"][gid]
        data = nav.index([primary], versions={primary: entry["files"][0]["revision"]})
        self.doc = {"manifest": {"generation": "a"*64}, "index": data,
                    "resolver": {"paths": {gid: primary}}, "binding": {}}
        patcher = patch.object(direct, "document", return_value=self.doc)
        patcher.start()
        self.addCleanup(patcher.stop)
        req = {"library": nav.LIBRARY, "generation": "a"*64, "system": spec["system"],
               "game": gid, "reservation": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
        return req, entry

    def test_self_contained_whitelist(self):
        for system, fmt in (("sega32x","32x"), ("n64","z64"), ("nds","nds"), ("psp","cso"), ("psp","iso")):
            self.assertTrue(direct.eligible({"platform":system,"format":fmt}))
            self.assertFalse(direct.eligible({"platform":system,"format":"zip"}))
        for system, fmt in (("mame","zip"), ("dreamcast","chd"), ("segacd","chd"), ("nes","fds"),
                            ("naomi","zip"), ("atomiswave","bin")):
            self.assertFalse(direct.eligible({"platform":system,"format":fmt}))

    def test_arcade_prepare_handoff_and_release(self):
        rom = self.file("roms/mame2010/clone.zip")
        parent = self.file("roms/mame2010/parent.zip")
        chd = self.file("roms/mame2010/clone/disk.chd")
        bios = self.file("roms/mame2010/board.zip")
        req, entry = self.setup_launch(self.spec("mame2010", rom, [(parent,"parent"),(chd,"chd"),
                                                               (bios,"arcade_bios")], "mame2010"))
        view = self.worker.view(self.session, create=True, extended=p.CAPABILITY)
        row = view["platforms"]["mame2010"][req["game"]]
        self.assertEqual((row["strategy"],row["romset"],row["content_set"]),("REMOTE_READ","mame2010",True))
        self.assertNotIn(parent, str(view))
        with patch.object(self.worker, "remote_identity", wraps=self.worker.remote_identity) as check:
            result = self.worker.prepare(self.session, req)
            self.assertEqual(result["result"], "PREPARED")
            self.assertTrue(all(not call.kwargs for call in check.call_args_list))
            offer = self.worker.control("handoff", self.session, req["reservation"])
        self.assertEqual(offer["mode"],"DIRECT_CONTENT")
        self.assertEqual(offer["content_digest"],result["content_digest"])
        self.assertEqual([x["path"] for x in offer["files"]], [x["path"] for x in entry["files"]])
        self.assertEqual(offer["source"], str(self.mount / rom))
        self.worker.probe.return_value = ("RUNNING", "b"*32)
        self.assertEqual(self.worker.control("attach", self.session, req["reservation"])["result"],"RUNNING")
        self.worker.probe.return_value = ("EXITED", "b"*32)
        self.assertEqual(self.worker.control("release", self.session, req["reservation"])["result"],"RELEASED")

    def test_legacy_arcade_blocked_and_original_view_shape(self):
        req, _ = self.setup_launch(self.spec("mame", self.file("roms/mame/one.zip"), romset="mame2003-plus"))
        view = self.worker.view(self.session, create=True)
        row = view["platforms"]["mame"][req["game"]]
        self.assertEqual(set(row), {"metadata","images","strategy","availability"})
        self.assertIsNone(row["strategy"])
        with self.assertRaises(mixed.Denied):
            self.worker.prepare(self.session, req)

    def test_cue_bios_technical_only_and_changed_resource_denied(self):
        cue = self.file("roms/segacd/game.cue", b'FILE "game.bin" BINARY\n TRACK 01 MODE1/2352\n')
        track = self.file("roms/segacd/game.bin")
        bios = self.file("bios/segacd/bios.bin")
        req, _ = self.setup_launch(self.spec("segacd", cue, [(bios,"bios")]))
        self.worker.view(self.session, create=True, extended=p.CAPABILITY)
        result = self.worker.prepare(self.session, req)
        self.assertEqual(result["result"],"PREPARED")
        offer = self.worker.control("handoff", self.session, req["reservation"])
        self.assertEqual(next(x for x in offer["files"] if x["kind"]=="bios")["strategy"],"LOCAL_TECHNICAL")
        self.assertEqual(next(x for x in offer["files"] if x["kind"]=="track")["path"],track)

    def test_gdi_tracks_and_missing_bios(self):
        gdi = self.file("roms/dreamcast/d.gdi", b"1\n1 0 4 2352 track01.bin 0\n")
        track = self.file("roms/dreamcast/track01.bin")
        with self.assertRaises(ValueError):
            p.build_body(self.mount,[self.spec("dreamcast",gdi)],1)
        bios = self.file("bios/dreamcast/boot.bin")
        body = p.build_body(self.mount,[self.spec("dreamcast",gdi,[(bios,"bios")])],1)
        self.assertEqual(body["games"][nav.game_id(gdi)]["files"][-1]["path"],track)

    def test_chd_bios_fds_and_psp(self):
        for system, fmt in (("dreamcast","chd"),("segacd","chd"),("nes","fds")):
            primary = self.file(f"roms/{system}/test.{fmt}")
            bios = self.file(f"bios/{system}/bios.bin")
            with self.assertRaises(ValueError):
                p.build_body(self.mount,[self.spec(system,primary)],1)
            p.build_body(self.mount,[self.spec(system,primary,[(bios,"bios")])],1)

    def test_mutated_dependency_after_prepare_blocks_handoff(self):
        rom = self.file("roms/mame2010/game.zip")
        dep = self.file("roms/mame2010/parent.zip")
        req, _ = self.setup_launch(self.spec("mame2010",rom,[(dep,"parent")],"mame2010"))
        self.worker.view(self.session, create=True, extended=p.CAPABILITY)
        self.worker.prepare(self.session,req)
        (self.mount / dep).write_bytes(b"changed")
        with self.assertRaises(mixed.Denied):
            self.worker.control("handoff",self.session,req["reservation"])

    def test_missing_dependency_blocks_and_retires(self):
        rom = self.file("roms/mame2010/game.zip")
        dep = self.file("roms/mame2010/parent.zip")
        req, _ = self.setup_launch(self.spec("mame2010",rom,[(dep,"parent")],"mame2010"))
        self.worker.view(self.session,create=True,extended=p.CAPABILITY)
        (self.mount / dep).unlink()
        with self.assertRaises(OSError):
            self.worker.prepare(self.session,req)
        self.assertFalse((self.runtime / mixed.GAME).exists())
        self.assertEqual(q.read_state(self.runtime,"mixed-retired-"+req["reservation"])["result"],"CANCELLED")

    def test_rollback_tampering_and_policy_pin(self):
        req, _ = self.setup_launch(self.spec("mame2010",self.file("roms/mame2010/game.zip"),romset="mame2010"))
        self.worker.view(self.session,create=True,extended=p.CAPABILITY)
        old = p.load(self.directory)["body"]
        p.activate(self.directory,self.sign(dict(old,revision=2,games={})))
        with self.assertRaisesRegex(ValueError,"rollback"):
            p.activate(self.directory,self.sign(old))
        with self.assertRaisesRegex(mixed.Denied,"CATALOG_PIN_CHANGED"):
            self.worker.prepare(self.session,req)
        envelope = c.decode(self.sign(dict(old,revision=3)))
        envelope["body"]["games"] = {}
        with self.assertRaises(ValueError):
            p.activate(self.directory,c.encode(envelope))

    def test_unsupported_romset_and_escape(self):
        rom = self.file("roms/mame2010/game.zip")
        with self.assertRaises(ValueError):
            p.build_body(self.mount,[self.spec("mame2010",rom,romset="fbneo")],1)
        cue = self.file("roms/psx/game.cue",b'FILE "../other.bin" BINARY\n')
        with self.assertRaises(ValueError):
            p.build_body(self.mount,[self.spec("psx",cue)],1)
        bios = self.file("roms/mame2010/private.bin")
        with self.assertRaises(ValueError):
            p.build_body(self.mount,[self.spec("mame2010",rom,[(bios,"bios")],"mame2010")],1)

    def test_rc11_arcade_per_game_romset(self):
        for system, romsets in (
            ("mame", ("fbneo", "mame2003-plus", "mame2010")),
            ("neogeo", ("fbneo", "mame2010")),
        ):
            rom = self.file(f"roms/{system}/game.zip")
            for romset in romsets:
                with self.subTest(system=system, romset=romset):
                    body = p.build_body(
                        self.mount,
                        [self.spec(system, rom, romset=romset)],
                        1,
                    )
                    entry = body["games"][nav.game_id(rom)]
                    self.assertEqual(entry["romset"], romset)

    def test_rc11_arcade_unsigned_stays_blocked(self):
        for system in ("mame", "neogeo"):
            self.assertFalse(direct.eligible({
                "platform": system, "format": "zip"
            }))

    def test_rc11_invalid_romsets_stay_blocked(self):
        for system, romset in (
            ("neogeo", "mame2003-plus"),
            ("mame2010", "fbneo"),
            ("fbneo", "mame2010"),
            ("mame", "arbitrary-core"),
        ):
            rom = self.file(f"roms/{system}/game.zip")
            with self.subTest(system=system, romset=romset):
                with self.assertRaises(ValueError):
                    p.build_body(
                        self.mount,
                        [self.spec(system, rom, romset=romset)],
                        1,
                    )

    def test_rc11_pcengine_hucard(self):
        rom = self.file("roms/pcengine/game.pce")

        self.assertFalse(direct.eligible({
            "platform": "pcengine", "format": "pce"
        }))

        body = p.build_body(
            self.mount,
            [self.spec(
                "pcengine", rom,
                romset="mednafen-pce-fast",
            )],
            1,
        )

        entry = body["games"][nav.game_id(rom)]
        self.assertEqual(entry["romset"], "mednafen-pce-fast")
        self.assertEqual(len(entry["files"]), 1)

        for romset in (None, "fbneo", "arbitrary-core"):
            with self.subTest(romset=romset):
                with self.assertRaises(ValueError):
                    p.build_body(
                        self.mount,
                        [self.spec("pcengine", rom, romset=romset)],
                        1,
                    )

        for extension in ("zip", "chd", "cue"):
            invalid = self.file(
                f"roms/pcengine/game.{extension}"
            )
            with self.assertRaises(ValueError):
                p.build_body(
                    self.mount,
                    [self.spec(
                        "pcengine", invalid,
                        romset="mednafen-pce-fast",
                    )],
                    1,
                )

        self.assertFalse(direct.eligible({
            "platform": "pcenginecd", "format": "chd"
        }))

    def test_rc11_neogeo_bios_not_a_game(self):
        paths = [
            "roms/mame/neogeo.zip",
            "roms/neogeo/NEOGEO.ZIP",
            "roms/neogeo/mslug.zip",
            "roms/pcengine/game.pce",
            "bios/neogeo.zip",
        ]

        actual = {row[0] for row in nav.choices(paths)}

        self.assertEqual(actual, {
            "roms/neogeo/mslug.zip",
            "roms/pcengine/game.pce",
        })

    def test_rc11_arcade_dependency_boundary(self):
        rom = self.file("roms/mame/game.zip")
        dep = self.file("roms/neogeo/parent.zip")
        with self.assertRaises(ValueError):
            p.build_body(
                self.mount,
                [self.spec(
                    "mame", rom,
                    [(dep, "parent")],
                    "fbneo",
                )],
                1,
            )

    def test_capability_negotiation(self):
        self.worker.source = None
        request = {"version":mixed.VERSION,"operation":"capabilities"}
        self.assertNotIn("extensions",mixed.command(request,self.worker))
        request["extensions"] = [p.CAPABILITY]
        self.assertEqual(mixed.command(request,self.worker)["extensions"],[p.CAPABILITY])
        with self.assertRaises(ValueError):
            mixed.validate(dict(request,extensions=["unknown"]))


if __name__ == "__main__":
    unittest.main()
