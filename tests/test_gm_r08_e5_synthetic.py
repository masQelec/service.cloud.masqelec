"""E5 isolated receiver: real HMAC/SQLite/ACK code, mocked LAN only."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import subprocess

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as d
import gaming_manager_lan as lan
import gaming_manager_port_evidence as pe
import gaming_manager_e5_synthetic as e5
from test_gm_r07_port_evidence_release import KEY


class E5(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        self.state=home/"gaming-manager";self.state.mkdir(mode=0o700)
        self.root=home/"gaming-manager-e5-synthetic-v1"
        self.lab=home/"trust";self.lab.mkdir(mode=0o700)
        self.real=self.state/"port-profile-lab-v1";self.real.mkdir(mode=0o700)
        with pe.ledger(self.real) as db:
            db.execute("INSERT INTO drafts VALUES (?,?)",("existing",b"preserve"))
        self.before=e5.snapshot(self.state)
        for name in ("real","probe-key","synthetic"):
            subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(self.lab/name)],check=True)
        e5.write(self.lab/"credentials.json",[dict(KEY,producer_id=lan.PRODUCER,key_id=lan.KEY_ID)])
        e5.write(self.lab/"pins.json",[{"identity":{"game_id":"gc-"+"b"*32}}])
        real=lan.pubkey(self.lab/"real.pub")
        lan.write_new(self.lab/"receiver-authorized-key",("restrict "+real+"\n").encode())
        self.route=patch.object(lan,"route",return_value=("192.168.1.114","eth0"))
        self.route.start();self.addCleanup(self.route.stop)
        self.env=patch.dict(os.environ,{"SSH_ORIGINAL_COMMAND":e5.COMMAND,"SSH_CONNECTION":"192.168.1.102 1234 192.168.1.114 22"})
        self.env.start();self.addCleanup(self.env.stop)
        self.result=e5.prepare(self.state,self.root,self.lab,self.lab/"synthetic.pub")
        self.raw=ex.private_read(self.root/"envelope.json",ex.MAX_BYTES)

    def recv(self,raw):
        return e5.guarded_receive(self.state,self.root,self.lab,raw)

    def test_exact_retry_timestamp_and_real_unchanged(self):
        ack=self.recv(self.raw)
        first=e5.inspect(self.state,self.root,self.lab,"first")
        self.assertEqual(self.recv(self.raw),ack)
        inv=ex.decode(self.raw,ex.MAX_BYTES); inv["mac"]="0"*64
        with self.assertRaises(ValueError): self.recv(ex.canonical(inv))
        self.assertEqual(self.recv(self.raw),ack)
        final=e5.inspect(self.state,self.root,self.lab,"final")
        self.assertEqual(first["received_at"],final["received_at"])
        self.assertEqual(first["ack_sha256"],final["ack_sha256"])
        self.assertEqual(e5.snapshot(self.state),self.before)

    def test_reject_other_valid_envelope_and_wrong_command(self):
        _,cred=e5.trust(self.lab)
        report=ex.decode(self.raw,ex.MAX_BYTES)["body"]["report"]
        report["identity"]["reservation"]="different"
        with self.assertRaises(ValueError):self.recv(ex.make(report,cred)[1])
        with patch.dict(os.environ,{"SSH_ORIGINAL_COMMAND":d.COMMAND}):
            with self.assertRaises(ValueError):self.recv(self.raw)
        with patch.dict(os.environ,{"SSH_CONNECTION":"192.168.1.99 1 192.168.1.114 22"}):
            with self.assertRaises(ValueError):self.recv(self.raw)
        self.assertFalse((self.root/"port-profile-lab-v1"/pe.DB).exists())

    def test_fail_closed_if_real_changes_and_no_reprepare(self):
        with self.assertRaises(FileExistsError):e5.prepare(self.state,self.root,self.lab,self.lab/"synthetic.pub")
        with pe.ledger(self.real) as db: db.execute("INSERT INTO drafts VALUES (?,?)",("new",b"x"))
        with self.assertRaises(ValueError):self.recv(self.raw)
        self.assertFalse((self.root/"port-profile-lab-v1"/pe.DB).exists())

    def test_no_existing_key_reuse(self):
        with self.assertRaises(ValueError):e5.prepare(self.state,self.root,self.lab,self.lab/"real.pub")

    def test_sender_two_phases_and_invalid_rejection(self):
        import importlib.util
        path=e5.SOURCE/"service.cloud.masqelec/tools/gaming_e5_synthetic_sender.py"
        spec=importlib.util.spec_from_file_location("e5_sender",path)
        sender=importlib.util.module_from_spec(spec);spec.loader.exec_module(sender)
        folder=self.state.parent/"runtime-evidence-e5-synthetic-v1"
        folder.mkdir(mode=0o700)
        for name,data in (("envelope.json",self.raw),("id_ed25519",b"fixture"),("known_hosts",b"fixture")):
            lan.write_new(folder/name,data)
        _,cred=e5.trust(self.lab)
        actual_exists=Path.exists
        sent=[]
        def exchange(args,raw,allowed):
            self.assertEqual(args[-1],e5.COMMAND)
            self.assertIn("StrictHostKeyChecking=yes",args)
            self.assertEqual(args[1:3],["-b","192.168.1.102"])
            self.assertTrue(allowed())
            sent.append(raw)
            try:return self.recv(raw)
            except ValueError:raise ValueError("DELIVERY_SSH_FAILED") from None
        with patch.object(sender.subprocess,"check_output",return_value=b"192.168.1.114 dev eth0 src 192.168.1.102"),patch.object(Path,"exists",lambda p: True if str(p)=="/sys/class/net/eth0/device" else actual_exists(p)),patch.object(sender.d,"exchange",side_effect=exchange):
            first=sender.run(folder,"first","192.168.1.114","192.168.1.102","eth0",cred)
            e5.inspect(self.state,self.root,self.lab,"first")
            retry=sender.run(folder,"retry","192.168.1.114","192.168.1.102","eth0",cred)
        self.assertTrue(first["hmac_ack"])
        self.assertTrue(retry["invalid_hmac_rejected"])
        self.assertTrue(retry["identical_ack"])
        self.assertEqual(sent[0],sent[1]);self.assertEqual(sent[0],sent[3])
        self.assertNotEqual(sent[0],sent[2])
        self.assertEqual(e5.inspect(self.state,self.root,self.lab,"final")["records"],1)
