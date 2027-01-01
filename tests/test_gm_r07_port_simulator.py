"""P4 scenario assumptions and exact distribution-block accounting."""
import copy
import unittest

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_adaptive as adaptive
import gaming_manager_port_profiler as pf
import gaming_manager_port_simulator as sim
from test_gm_r07_port_profiler import synthetic


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.port,self.report,self.mapping=synthetic()
        self.draft=pf.generate(self.port,self.report,self.mapping)
        self.size=self.report["image"]["bytes"]
        self.tree=self.report["verity"]["tree_bytes"]
        self.target="Amlogic-ng.arm"
        self.base=sim.default_scenarios([self.target])["scenarios"][0]

    def scenarios(self,*rows):
        return {"schema":sim.SCENARIOS,"scenarios":list(rows)}

    def model(self,**changes):
        row=dict(self.base,**changes)
        return sim.simulate(self.port,self.draft,self.scenarios(row))["results"][0]

    def test_default_determinism_and_targets(self):
        a=sim.simulate(self.port,self.draft)
        self.assertEqual(native.canonical(a),native.canonical(sim.simulate(self.port,self.draft)))
        self.assertEqual(len(a["results"]),10)
        self.assertEqual({r["target"] for r in a["results"]},sq.TARGETS)
        self.assertEqual(a["reference_link_bps"],100000000)
        self.assertFalse(a["validated"])
        self.assertFalse(a["eligible_for_signing"])
        self.assertTrue(all(r["physical_validation"]=="PENDING" for r in a["results"]))

    def test_cold_warm_partial_exact_bytes(self):
        a=self.model()
        b=self.model(cache_mode="WARM")
        c=self.model(cache_mode="PARTIAL",cached_block_runs=[[2,2],[7,7]])
        key="PRELOAD_FULL"
        self.assertEqual(a["profiles"][key]["initial"]["missing_image_payload_bytes"],self.size)
        self.assertEqual(b["profiles"][key]["initial"]["missing_image_payload_bytes"],0)
        self.assertGreater(b["profiles"][key]["initial"]["verified_read_ms"],0)
        self.assertEqual(c["profiles"][key]["initial"]["missing_image_payload_bytes"],self.size-sq.BLOCK-4096)
        pr=c["profiles"]["PRELOAD_PROGRESSIVE"]
        self.assertEqual(pr["initial"]["logical_bytes"],2*sq.BLOCK+4096)
        self.assertEqual(pr["initial"]["missing_image_payload_bytes"],sq.BLOCK)
        self.assertEqual(pr["initial"]["logical_bytes"]+pr["remaining"]["logical_bytes"],self.size)
        self.assertEqual(b["profiles"]["PRELOAD_PROGRESSIVE"]["background_status"],"DEFERRED_FULL_VFS_HINT")
        self.assertIsNone(b["profiles"]["PRELOAD_PROGRESSIVE"]["background_estimate_ms"])
        st=a["profiles"]["STREAM_CACHED"]
        self.assertEqual(st["initial"]["logical_bytes"],0)
        self.assertEqual(st["remaining"]["missing_image_payload_bytes"],self.size)
        self.assertIsNone(st["foreground_stall_ms"])

    def test_link_competition_and_background_gates(self):
        a=self.model()
        b=self.model(link_bps=50000000)
        c=self.model(competing_bps=25000000,background_idle_permille=500)
        k="PRELOAD_FULL"
        self.assertEqual(a["effective_payload_bytes_s"],9375000)
        self.assertGreater(b["profiles"][k]["initial"]["serial_estimate_ms"],a["profiles"][k]["initial"]["serial_estimate_ms"])
        self.assertEqual(c["effective_payload_bytes_s"],6250000)
        p="PRELOAD_PROGRESSIVE"
        self.assertGreater(c["profiles"][p]["background_estimate_ms"],a["profiles"][p]["background_estimate_ms"])
        self.assertEqual(self.model(background_idle_permille=0)["profiles"][p]["background_status"],"PAUSED_ASSUMED")
        self.assertEqual(self.model(media_idle_at_start=False)["recommendation"],"DEFER_MEDIA_ACTIVE")
        self.assertEqual(self.model(link_bps=0)["recommendation"],"LOCAL_OR_USB_NO_NETWORK_CAPACITY")
        self.assertEqual(self.model(link_bps=0,cache_mode="WARM")["recommendation"],"HOLD_STORAGE_UNKNOWN")

    def test_storage_and_operator_limits(self):
        ready=dict(storage_budget_bytes=self.size,storage_free_bytes=self.size+self.tree+1024,
                   storage_reserve_bytes=1024)
        self.assertEqual(self.model(**ready)["recommendation"],"PRELOAD_FULL_SCENARIO_FEASIBLE")
        self.assertEqual(self.model()["recommendation"],"HOLD_STORAGE_UNKNOWN")
        for changed in (dict(ready,storage_budget_bytes=self.size-1),
                        dict(ready,storage_free_bytes=self.size+self.tree+1023)):
            for mode in ("COLD","WARM"):
                self.assertEqual(self.model(cache_mode=mode,**changed)["recommendation"],"LOCAL_OR_USB_STORAGE")
        self.assertEqual(self.model(**ready,max_preload_ms=1)["recommendation"],"LOCAL_OR_USB_PRELOAD_LIMIT")
        self.assertEqual(self.model(storage_budget_bytes=0)["storage"]["status"],"INSUFFICIENT")

    def test_cloud_cap_and_no_experiment(self):
        draft=pf.generate(self.port,self.report,self.mapping,
                          reference_link_bps=1000000000,background_cap_bytes_s=64*sq.MIB)
        a=sim.simulate(self.port,draft)
        r=next(r for r in a["results"] if r["scenario"]=="reference-cold")
        cap=r["profiles"]["PRELOAD_PROGRESSIVE"]["background_logical_cap_bytes_s"]
        self.assertEqual(cap,adaptive.REFERENCE_LINK_BPS//8)
        x=copy.deepcopy(self.draft);x["experiments"]={}
        result=sim.simulate(self.port,x,self.scenarios(self.base))["results"][0]
        self.assertIsNone(result["profiles"]["PRELOAD_PROGRESSIVE"])
        self.assertEqual(result["progressive_status"],"NO_P3_EXPERIMENT")

    def test_reject_bad_inputs_and_unqualified_draft(self):
        for changed in ({"link_bps":-1},{"efficiency_permille":1001},{"cache_mode":"PARTIAL","cached_block_runs":[[5,9]]},
                        {"cache_mode":"COLD","cached_block_runs":[[0,0]]},{"verified_read_bytes_s":0},
                        {"media_idle_at_start":1},{"storage_free_bytes":True},{"target":"other"}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):self.model(**changed)
        with self.assertRaises(ValueError):
            sim.simulate(self.port,self.draft,self.scenarios(self.base,self.base))
        for key,value in (("image_sha256","f"*64),("engine",{})):
            d=copy.deepcopy(self.draft);d["identity"][key]=value
            with self.assertRaises(ValueError):sim.simulate(self.port,d)
        d=copy.deepcopy(self.draft);d["descriptor_draft"]["profiles"][self.target]["validated"]=True
        with self.assertRaises(ValueError):sim.simulate(self.port,d)
