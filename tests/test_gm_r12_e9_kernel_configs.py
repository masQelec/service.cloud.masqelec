import tempfile
import unittest
from pathlib import Path
from gaming_manager_simple_profiles import NG, NE, COMMON_BUILD_DEFAULTS
import gaming_manager_kernel_configs as k


class KernelConfigs(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        self.state=self.home/"state"
        self.state.mkdir(mode=0o700)
        self.paths={target:self.config(target) for target in (NG,NE)}

    def config(self,target,version="21",extra=""):
        path=self.home/"GitHub/KodiELEC"/("build.CoreELEC-"+target+"-"+version)/"linux-4.9"/".config"
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_LZ4=y\n"+extra)
        return path

    def test_detect_once_reuse_verified_pins(self):
        self.assertEqual(k.resolve(self.state,COMMON_BUILD_DEFAULTS,home=self.home),self.paths)
        self.assertIsNotNone(k.read(self.state))
        self.config(NG,"22","CONFIG_OTHER=y\n")
        # Newly discovered ambiguity must not override saved selection.
        self.assertEqual(k.resolve(self.state,COMMON_BUILD_DEFAULTS,home=self.home),self.paths)
        with self.assertRaisesRegex(ValueError,"AMBIGUOUS"):
            k.redetect(self.state,home=self.home)
        self.assertEqual(k.resolve(self.state,COMMON_BUILD_DEFAULTS),self.paths)

    def test_changed_pin_and_reapproval(self):
        self.paths[NG].write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_LZ4=y\nCONFIG_OTHER=y\n")
        k.save(self.state,self.paths)
        self.paths[NG].write_text(self.paths[NG].read_text()+"CONFIG_TEST=y\n")
        with self.assertRaisesRegex(ValueError,"CHANGED"):
            k.resolve(self.state,COMMON_BUILD_DEFAULTS)
        k.save(self.state,self.paths)
        self.assertEqual(k.resolve(self.state,COMMON_BUILD_DEFAULTS),self.paths)

    def test_missing_and_incompatible_are_not_saved(self):
        self.paths[NE].unlink()
        with self.assertRaisesRegex(ValueError,"NOT_FOUND"):
            k.resolve(self.state,COMMON_BUILD_DEFAULTS,home=self.home)
        self.assertIsNone(k.read(self.state))
        self.config(NE).write_text("CONFIG_SQUASHFS=y\n")
        with self.assertRaises(ValueError):
            k.resolve(self.state,COMMON_BUILD_DEFAULTS,home=self.home)
        self.assertIsNone(k.read(self.state))

    def test_real_build_layout_ignores_install_copy(self):
        for target,path in self.paths.items():
            dest=path.parent.parent/"build"/path.parent.name/".config"
            dest.parent.mkdir(parents=True)
            path.rename(dest)
            copy=dest.parents[2]/"install_pkg"/path.parent.name/".image"/".config"
            copy.parent.mkdir(parents=True);copy.write_text("not the generated config")
            self.paths[target]=dest
        self.assertEqual(k.discover(self.home),self.paths)
        self.assertEqual(k.resolve(self.state,COMMON_BUILD_DEFAULTS,home=self.home),self.paths)

    def test_existing_port_import_only_asks_for_source_folder(self):
        from unittest.mock import Mock, patch
        from types import SimpleNamespace
        from gaming_manager_desktop import App
        from lib import gaming_navigation as nav
        app=Mock()
        gid="gc-"+"a"*32
        app.workspace={"generation":"a"*64}
        app.library=SimpleNamespace(games={gid:{"title":"Galaxy"}},state=lambda _: "NATIVE",
                                    manifest={"library":nav.LIBRARY})
        app.jobs.state=self.state
        app.choose_path.return_value=str(self.home)
        app.ask.side_effect=lambda *a,**kw:kw["choices"][1]
        app.authorize.return_value=True
        with patch("gaming_manager_e7_ui.choose_build",return_value=("select",COMMON_BUILD_DEFAULTS)), \
             patch("gaming_manager_kernel_configs.resolve",return_value=self.paths), \
             patch("gaming_manager_port_import.request",return_value={"test":True}) as req:
            App.plan_port(app)
        app.choose_path.assert_called_once_with(directory=True,title="Carpeta local del port adaptado (gamedata y embedded)")
        app.submit.assert_called_once_with("port-import",{"request":{"test":True}})
        self.assertEqual(req.call_args.args[5],self.paths)
        self.assertEqual(req.call_args.args[7],COMMON_BUILD_DEFAULTS)
        self.assertEqual(req.call_args.args[8],None)
