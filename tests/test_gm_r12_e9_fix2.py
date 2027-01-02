import os
import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace
from pathlib import Path
from lib import native_port_manifest as n, gaming_navigation as nav
import gaming_manager_simple_profiles as sp
import gaming_manager_prepared_port as review
import test_gm_r12_e8 as e8tests
from gaming_import_transfer import record


class Wizard(unittest.TestCase):
    def test_cancel_or_pin_selected_recipe(self):
        from gaming_manager_desktop import App
        app=Mock()
        gid="gc-"+"a"*32
        app.workspace={"generation":"a"*64}
        app.library=SimpleNamespace(games={gid:{"title":"Galaxy"}},state=lambda _: "NATIVE",
                                    manifest={"library":nav.LIBRARY})
        app.jobs.state=Mock()
        app.choose_path.return_value="/tmp/source"
        app.ask.side_effect=lambda *a,**kw:kw["choices"][1]
        app.authorize.return_value=True
        chosen=dict(compression="none",level=None,block_bytes=262144)
        with patch("gaming_manager_simple_profiles.load",return_value=sp.empty()), \
             patch("gaming_manager_e7_ui.choose_build",return_value=None) as dialog, \
             patch("gaming_manager_kernel_configs.resolve") as kernels:
            App.plan_port(app)
            kernels.assert_not_called();app.submit.assert_not_called()
        with patch("gaming_manager_simple_profiles.load",return_value=sp.empty()), \
             patch("gaming_manager_e7_ui.choose_build",return_value=("select",chosen)), \
             patch("gaming_manager_kernel_configs.resolve",return_value={}) as kernels, \
             patch("gaming_manager_port_import.request",return_value={"test":True}) as req, \
             patch("gaming_manager_simple_profiles.save") as save:
            App.plan_port(app)
            kernels.assert_called_once_with(app.jobs.state,chosen)
            self.assertEqual(req.call_args.args[7],chosen)
            save.assert_called_once_with(app.jobs.state,gid=gid,build=chosen)
        app.reset_mock()
        app.authorize.return_value=False
        with patch("gaming_manager_simple_profiles.load",return_value=sp.empty()), \
             patch("gaming_manager_e7_ui.choose_build",return_value=("select",chosen)), \
             patch("gaming_manager_kernel_configs.resolve",return_value={}), \
             patch("gaming_manager_port_import.request") as req:
            App.plan_port(app)
            req.assert_not_called();app.submit.assert_not_called()


    @unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),"No graphical display")
    def test_real_recipe_dialog(self):
        import gaming_manager_desktop as ui
        from gaming_manager_e7_ui import choose_build
        ui.init_gtk()
        class Manager:pass
        Manager.__module__=ui.__name__
        manager=Manager();manager.root=ui.Gtk.Window()
        def widgets(w):
            yield w
            child=w.get_first_child()
            while child is not None:
                yield from widgets(child);child=child.get_next_sibling()
        def response(dialog):
            fields=[w for w in widgets(dialog.get_content_area()) if isinstance(w,ui.Gtk.DropDown)]
            self.assertEqual(len(fields),2)
            fields[0].set_selected(0);fields[1].set_selected(list(sp.COMMON_BLOCKS).index(262144))
            return ui.Gtk.ResponseType.OK
        try:
            with patch.object(ui,"wait_response",side_effect=response):
                self.assertEqual(choose_build(manager,sp.COMMON_BUILD_DEFAULTS,importing=True),
                                 ("select",dict(compression="none",level=None,block_bytes=262144)))
            with patch.object(ui,"wait_response",return_value=ui.Gtk.ResponseType.CANCEL):
                self.assertIsNone(choose_build(manager,sp.COMMON_BUILD_DEFAULTS,importing=True))
        finally:manager.root.destroy()


class Prepared(unittest.TestCase):
    def setUp(self):
        # Reuse the existing synthetic E8 identities without inheriting tests.
        e8tests.E8.setUp(self)
        from test_gm_r07_port_profiler import synthetic
        from lib import gaming_native_registry as registry
        _,report,_=synthetic()
        report.update(resource_revision=self.prior["revision"],data_bytes=self.prior["data_bytes"],
                      files=sum(x["kind"]=="file" for x in self.prior["entries"]),
                      directories=sum(x["kind"]=="directory" for x in self.prior["entries"]))
        body=sp.generate_lab(self.prior,report,sp.empty(),self.gid)
        row=dict(self.editorial,resource_revision=self.prior["revision"])
        self.report=dict(schema="gaming-manager-port-import/1",status="PREPARED_LOCAL",classification="NEW",
                        game_id=self.gid,port=self.prior,editorial=row,descriptor_draft=body,
                        signed=False,published=False,validated=False,eligible_for_signing=False)
        out=self.job/"result";out.mkdir(mode=0o700)
        record(out,self.report,"report.json")
        self.before=(out/"report.json").read_bytes()
        self.jid=self.job.name

    def test_profile_only_preserves_other_target_and_receipt(self):
        base=self.report["descriptor_draft"]
        values=dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_percent=25)
        draft=review.update(self.state,self.jid,target=sp.NG,values=values)
        body=draft["descriptor"]
        self.assertEqual(body["image"],base["image"])
        self.assertEqual(body["verity"],base["verity"])
        self.assertEqual(body["profiles"][sp.NE],base["profiles"][sp.NE])
        self.assertEqual(body["profile_revision"],base["profile_revision"]+1)
        self.assertEqual(review.update(self.state,self.jid,target=sp.NG,values=values),draft)
        self.assertEqual((self.job/"result/report.json").read_bytes(),self.before)
        self.assertFalse(draft["signed"]);self.assertFalse(draft["published"])

    def test_new_editorial_does_not_change_technical_identity(self):
        draft=review.update(self.state,self.jid,editorial={"description":"Texto nuevo"})
        self.assertEqual(draft["editorial_row"]["description"],"Texto nuevo")
        self.assertEqual(draft["descriptor"],self.report["descriptor_draft"])
        self.assertEqual(draft["port"],self.prior)
        with self.assertRaises(ValueError):
            review.update(self.state,self.jid,editorial={"resource_revision":"a"*64})

    def test_tamper_and_invalid_target(self):
        with self.assertRaises(ValueError):review.update(self.state,self.jid,target="unknown",values=sp.DEFAULTS)
        review.update(self.state,self.jid,editorial={"description":"Texto"})
        path=self.job/review.REVIEW
        data=n.decode(path.read_bytes());data["receipt_sha256"]="0"*64
        sp.atomic(path,n.canonical(data))
        with self.assertRaisesRegex(ValueError,"RECEIPT"):review.current(self.state,self.jid,self.report)
