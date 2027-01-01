"""Local signature diagnostics, direct inventory and real queue regressions."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess
import sys
import time

from lib import gaming_navigation as nav, gaming_catalog as c
from gaming_manager import direct_scan
from gaming_manager_diagnostics import lines
from gaming_manager_desktop_model import Jobs
from gaming_manager_queue import PersistentJobs
import gaming_manager_operations as operations
from gaming_import_transfer import private_dir


class Remote:
    def __init__(self, rows):
        self.rows = rows
    def path(self, root):
        return root
    def run(self, cmd, root, *flags):
        return json.dumps(self.rows.get(root, [])).encode()


def entry(path, mod=None):
    return {"Path":path, "Size":10, "IsDir":False, "ModTime":mod}


class Fix2(unittest.TestCase):
    def test_native_and_bios_dates_not_rom_identities(self):
        time_value = "2026-12-29T05:06:07.123456789Z"
        rows = {"roms":[entry("nes/A.nes", time_value),entry("nes/readme.txt")],
                "bios":[entry("bios.bin")], "ports":[entry("smg/game.squashfs","invalid")]}
        indexed = direct_scan(Remote(rows))
        gid = nav.game_id("roms/nes/A.nes")
        self.assertEqual(list(indexed["games"]), [gid])
        from gaming_ubuntu_download import timestamp
        self.assertEqual(indexed["games"][gid]["resource_revision"],
                         c.digest(c.encode(["roms/nes/A.nes",10,timestamp(time_value)])))
        for bad in (None, "bad"):
            rows["roms"][0]["ModTime"] = bad
            with self.assertRaisesRegex(ValueError,"DIRECT_TIMESTAMP_UNVERIFIED"):
                direct_scan(Remote(rows))

    def test_case_collision_still_rejected(self):
        with self.assertRaisesRegex(ValueError,"REMOTE_CASE_COLLISION"):
            direct_scan(Remote({"ports":[entry("SMG/a"),entry("smg/A")]}))

    def test_known_error_and_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"unsafe"
            path.mkdir(mode=0o755)
            path.chmod(0o755)
            try:
                private_dir(path)
            except ValueError as exc:
                log=lines("seal",exc)
            self.assertIn("BLOCKED=PRIVATE_DIRECTORY_UNSAFE",log)
            self.assertIn("tools/gaming_import_transfer.py",log)
            self.assertNotIn(tmp,log)
            result=json.loads(log.split("DIAGNOSTIC=",1)[1])
            self.assertTrue(all(f["line"]>0 for f in result["frames"]))

    def test_unknown_exception_and_subprocess_do_not_leak(self):
        for exc in (ValueError("VERY_SECRET_TOKEN"), ValueError("/home/ubuntu/private key"),
                    subprocess.CalledProcessError(1,["private command"],stderr=b"secret stderr")):
            try: raise exc
            except Exception as caught: log=lines("seal",caught)
            for secret in ("VERY_SECRET_TOKEN","/home/ubuntu","private command","secret stderr"):
                self.assertNotIn(secret,log)
            self.assertIn("DIAGNOSTIC=",log)

    def test_cli_failure_has_safe_diagnostic(self):
        argv=["seal","--dist=/tmp/no","--ref=bad","--public-key=/tmp/key",
              "--stage=/tmp/stage","--generation=bad","--key-directory=/tmp/keys",
              "--authorize-sign","--output=/tmp/not-created"]
        with patch.object(sys,"argv",["operations",*argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as ex: operations.main()
        self.assertEqual(ex.exception.code,2)
        log=out.getvalue()
        self.assertIn("BLOCKED=BASELINE_REF",log)
        self.assertIn("tools/gaming_ubuntu_stage.py",log)
        self.assertNotIn("/tmp/",log)
        self.assertIn("PUBLICATION=NO",log)

    def test_persistent_real_cli_and_launch_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)/"jobs"
            client=PersistentJobs(state)
            fields={"dist":"/tmp/no","ref":"bad","public-key":"/tmp/k",
                    "stage":"/tmp/stage","generation":"bad","key-directory":"/tmp/keydir",
                    "approved":True}
            # Fixed command validation requires a syntactically valid generation/ref.
            fields["ref"]="0"*40
            fields["generation"]="1"*64
            jid=client.submit("seal",fields)
            jobs=Jobs(state,persistent=True)
            try:
                end=time.monotonic()+15
                while jobs.rows[jid]["status"] not in {"DONE","FAILED"}:
                    jobs.tick()
                    self.assertLess(time.monotonic(),end)
                    time.sleep(.025)
                self.assertEqual(jobs.rows[jid]["status"],"FAILED")
                self.assertIn("DIAGNOSTIC=",jobs.log(jid))
                self.assertIn("PUBLICATION=NO",jobs.log(jid))
                self.assertNotIn("/tmp/no",jobs.log(jid))
                second=client.submit("seal",fields)
                with patch("gaming_manager_desktop_model.subprocess.Popen",side_effect=OSError("SECRET")):
                    jobs.tick()
                self.assertEqual(jobs.rows[second]["status"],"FAILED")
                self.assertIn("DIAGNOSTIC=",jobs.log(second))
                self.assertNotIn("SECRET",jobs.log(second))
                third=client.submit("seal",fields)
                from lib.rclone_two_mount_journal import _replace_private
                _replace_private(state/third/"command.json",b'["not-a-command"]')
                jobs.tick()
                self.assertEqual(jobs.rows[third]["status"],"FAILED")
                self.assertIn("BLOCKED=QUEUE_COMMAND_INVALID",jobs.log(third))
            finally:
                jobs.close()
            reopened=PersistentJobs(state)
            self.assertIn("DIAGNOSTIC=",reopened.log(second))
            self.assertIn("DIAGNOSTIC=",reopened.log(jid))


if __name__=="__main__":
    unittest.main()
