"""E2 targeted tests: LAN fences, private persistence and durable receipt metadata."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import gaming_manager_lan as lan
import gaming_manager_port_evidence as pe
from lib import gaming_runtime_evidence_delivery as d
from test_r01_o13 import Delivery as O13Delivery


class LAN(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state=Path(self.temp.name)

    def test_persistent_default_and_edit(self):
        self.assertEqual(lan.load(self.state),lan.DEFAULT)
        new=dict(lan.DEFAULT,host="192.168.10.2",port=2222)
        lan.save(self.state,new)
        self.assertEqual(lan.load(self.state),new)
        self.assertEqual((self.state/lan.NAME).stat().st_mode & 0o777,0o600)
        for host in ("8.8.8.8","127.0.0.1","169.254.1.1","100.64.0.1","master.local","192.168.1.01"):
            with self.assertRaises(ValueError):lan.save(self.state,dict(new,host=host))
        self.assertEqual(lan.load(self.state),new)

    def test_symlink_and_invalid_port(self):
        with self.assertRaises(ValueError):lan.save(self.state,dict(lan.DEFAULT,port=True))
        target=self.state/"elsewhere";target.write_text("unchanged")
        (self.state/lan.NAME).symlink_to(target)
        with self.assertRaises(OSError):lan.save(self.state,lan.DEFAULT)
        self.assertEqual(target.read_text(),"unchanged")

    def test_direct_route_only(self):
        row={"dev":"eth0","prefsrc":"192.168.1.20"}
        with patch.object(lan.subprocess,"check_output",return_value=json.dumps([row])),patch.object(Path,"exists",return_value=True):
            self.assertEqual(lan.route(lan.DEFAULT["host"]),("192.168.1.20","eth0"))
        with patch.object(lan.subprocess,"check_output",return_value=json.dumps([dict(row,gateway="192.168.1.1")])),patch.object(Path,"exists",return_value=True):
            with self.assertRaises(ValueError):lan.route(lan.DEFAULT["host"])
        with patch.object(lan.subprocess,"check_output",return_value=json.dumps([row])),patch.object(Path,"exists",return_value=False):
            with self.assertRaises(ValueError):lan.route(lan.DEFAULT["host"])

    def test_probe_requires_pinned_key_and_success(self):
        for name in ("probe-key","master-known-hosts"):
            f=self.state/name;f.write_bytes(b"fixture");f.chmod(0o600)
        with patch.object(lan,"route",return_value=("192.168.1.20","eth0")),patch.object(lan.socket,"create_connection"),patch.object(lan.subprocess,"run",return_value=MagicMock(returncode=0,stdout=b"")) as ssh:
            r=lan.probe(self.state,self.state)
            self.assertEqual(r["authentication"],"PASS")
            args=ssh.call_args.args[0]
            self.assertIn("StrictHostKeyChecking=yes",args)
            self.assertIn("IdentityAgent=none",args)
            self.assertEqual(args[-1],lan.PROBE)
            self.assertEqual(args[1:3],["-b","192.168.1.20"])
            ssh.return_value.returncode=255
            self.assertEqual(lan.probe(self.state,self.state)["authentication"],"HOLD")

    def test_wrong_peer_and_routed_peer_rejected(self):
        with patch.dict(os.environ,{"SSH_CONNECTION":"192.168.1.99 1 192.168.1.20 22"}),patch.object(lan,"route",return_value=("192.168.1.20","eth0")):
            with self.assertRaises(ValueError):lan.receive(self.state)
        with patch.dict(os.environ,{"SSH_CONNECTION":"192.168.1.102 1 192.168.1.20 22"}),patch.object(lan,"route",side_effect=ValueError("route")):
            with self.assertRaises(ValueError):lan.receive(self.state)

    def test_prepare_lab_only_and_no_overwrite(self):
        import subprocess
        import gaming_manager_port_tasks as tasks
        import gaming_manager_port_release as release
        for name in ("delivery","host"):
            subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(self.state/name)],check=True)
        proof={"tree_sha256":"f078c07e8d6250539f554851b8dc6dd502bd1391a0aa38fceb6bd442ae61a4c1",
               "root_hash":"5e0289d39aad075f30270cb4e23291946f76cdd299c7d79c1ecf5c5ed247ce10"}
        ctx={"descriptor_sha256":"f594cb379663328521a98707d0d89b2822e8c03ad3219dd3db1d3a0d6f91b517",
             "manifest_digest":"234f2e3b1d5be009db88a303a92fca131e993e6ec7a6a4251722fa7f6831a4ff",
             "catalog_parent":"2ffc6bdac44635ff136fa0f0cb7115329371d84c"}
        cfg={k:"/fixture/"+k for k in ("dist","context","descriptor","public_key")}
        folder=self.state/"lab"
        args=(self.state,cfg,self.state/"delivery.pub",self.state/"host.pub",Path(lan.__file__).parents[1])
        with patch.object(tasks,"pinned_request",return_value={}),patch.object(tasks,"galaxy",return_value={"status":"LOCAL_INTEGRITY_PASS","integrity":proof}),patch.object(tasks,"base_inputs",return_value=({}, {}, ctx)),patch.object(release,"identities",return_value={"Amlogic-ng.arm":{"profile_revision":1}}),patch.object(lan,"lab_dir",return_value=folder),patch.object(lan,"route",return_value=("192.168.1.20","eth0")):
            result=lan.prepare(*args)
            key=json.loads((folder/"master-key.json").read_bytes())
            self.assertEqual(len(key["key_hex"]),64)
            self.assertNotIn(key["key_hex"],json.dumps(result))
            self.assertFalse(result["receiver_enabled"])
            self.assertIn('restrict,from="192.168.1.102",command=',(folder/"receiver-authorized-key").read_text())
            self.assertIn('restrict,from="192.168.1.20",command="/bin/true"',(folder/"master-probe-authorized-key").read_text())
            self.assertEqual((folder/"master-key.json").stat().st_mode & 0o777,0o600)
            with self.assertRaises(FileExistsError):lan.prepare(*args)
            self.assertEqual(json.loads((folder/"master-key.json").read_bytes()),key)

    def test_no_receipt_for_empty_state(self):
        self.assertIsNone(lan.last_received(self.state))


class Receipt(O13Delivery):
    def test_first_delivery_timestamp_persistent_and_idempotent(self):
        self.assertIsNone(lan.last_received(self.folder))
        with self.assertRaises(ValueError):
            self.send(self.raw[:-1]+b"x")
        self.assertIsNone(lan.last_received(self.folder))
        ack=self.send(self.raw)
        received=lan.last_received(self.folder)
        self.assertEqual(received["id"],self.eid)
        self.assertTrue(received["received_at"].endswith("Z"))
        self.assertEqual(self.send(self.raw),ack)
        self.assertEqual(lan.last_received(self.folder),received)
        with pe.ledger(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0],1)
