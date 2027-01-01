"""Directed tests: GNOME read-only preferences and app-local styling."""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from gaming_manager_appearance import DesktopAppearance, find_stylesheet, icon_names, theme_roots, resolve_icon, themed_image, diagnose_user_css


class Signals:
    def __init__(self):
        self.handlers = {}
        self.serial = 0

    def connect(self, name, cb):
        self.serial += 1
        self.handlers[self.serial] = (name, cb)
        return self.serial

    def disconnect(self, handle):
        del self.handlers[handle]

    def emit(self, name, *args):
        for signal, cb in tuple(self.handlers.values()):
            if signal == name:
                cb(self, *args)


class Settings(Signals):
    def __init__(self):
        super().__init__()
        self.values = {"gtk-theme-name": "Adwaita-empty", "gtk-icon-theme-name": "Initial"}

    def get_property(self, key):
        return self.values[key]

    def set_property(self, key, value):
        self.values[key] = value
        self.emit("notify::" + key, None)


class Gnome(Signals):
    def __init__(self):
        super().__init__()
        self.values = {"gtk-theme": "Custom", "icon-theme": "Papirus"}
        self.props = SimpleNamespace(settings_schema=self)

    def has_key(self, key):
        return key in self.values

    def get_string(self, key):
        return self.values[key]

    def select(self, key, value):
        self.values[key] = value
        self.emit("changed::" + key, key)


class Style(Signals):
    def __init__(self):
        super().__init__()
        self.dark = False
        self.high = False

    def get_dark(self):
        return self.dark

    def get_high_contrast(self):
        return self.high

    def get_accent_color(self):
        return SimpleNamespace(value_nick="blue")


class Provider(Signals):
    def load_from_path(self, path):
        self.path = Path(path)
        content = self.path.read_text()
        if content == "INVALID":
            self.emit("parsing-error", None, SimpleNamespace(domain="error"))
        elif content == "WARNING":
            self.emit("parsing-error", None, SimpleNamespace(domain="warning"))


class PathTests(unittest.TestCase):
    def test_icon_names_and_no_symbolic_only(self):
        self.assertEqual(icon_names("folder-symbolic"), ["folder", "folder-symbolic", "image-missing"])
        self.assertEqual(icon_names("folder"), ["folder", "folder-symbolic", "image-missing"])

    def test_exact_icon_priority_and_fallback(self):
        class Theme:
            def __init__(self, names): self.names = names
            def has_icon(self, name): return name in self.names
        for names, want in [
            ({"folder","folder-symbolic","image-missing"}, "folder"),
            ({"folder-symbolic","image-missing"}, "folder-symbolic"),
            ({"image-missing"}, "image-missing"),
            (set(), "image-missing")]:
            self.assertEqual(resolve_icon(Theme(names), "folder-symbolic"), want)

    def test_icon_refresh_and_disconnect(self):
        class Theme(Signals):
            names={"folder-symbolic","image-missing"}
            def has_icon(self,name): return name in self.names
        class Image(Signals):
            def get_display(self): return display
            def set_from_icon_name(self,name): self.name=name
        display=object();theme=Theme()
        gtk=SimpleNamespace(Image=Image,IconTheme=SimpleNamespace(get_for_display=lambda _:theme))
        gdk=SimpleNamespace(Display=SimpleNamespace(get_default=lambda:display))
        image=themed_image(gtk,gdk,"folder-symbolic")
        self.assertEqual(image.name,"folder-symbolic")
        image.emit("realize")
        theme.names={"folder","image-missing"}
        theme.emit("changed")
        self.assertEqual(image.name,"folder")
        image.emit("unrealize")
        self.assertFalse(theme.handlers)
        theme.names={"image-missing"}
        image.emit("realize")
        self.assertEqual(image.name,"image-missing")
        image.emit("unrealize")

    def test_version_dark_and_gtk3_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in ("Custom/gtk-3.0/gtk.css", "Custom/gtk-4.0/gtk.css",
                             "Custom/gtk-4.0/gtk-dark.css", "Custom/gtk-4.22/gtk.css"):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(find_stylesheet("Custom", False, 22, [root]), root/"Custom/gtk-4.22/gtk.css")
            self.assertEqual(find_stylesheet("Custom", True, 20, [root]), root/"Custom/gtk-4.0/gtk-dark.css")
            self.assertIsNone(find_stylesheet("../Custom", True, 22, [root]))
            self.assertIsNone(find_stylesheet("Missing", False, 22, [root]))
            (root/"Custom/gtk-4.0/gtk.css").unlink()
            (root/"Custom/gtk-4.0/gtk-dark.css").unlink()
            (root/"Custom/gtk-4.22/gtk.css").unlink()
            self.assertIsNone(find_stylesheet("Custom", True, 22, [root]))

    def test_xdg_roots_precedence(self):
        self.assertEqual(theme_roots(Path("/home/test"), {
            "XDG_DATA_HOME": "/local", "XDG_DATA_DIRS": "/d1:bad:/d2"
        })[:4], tuple(map(Path, ["/local/themes", "/home/test/.themes", "/d1/themes", "/d2/themes"])))


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name, body in (("Custom", "OK"), ("Broken", "INVALID"), ("Deprecated", "WARNING")):
            folder = self.root/name/"gtk-4.0"
            folder.mkdir(parents=True)
            (folder/"gtk.css").write_text(body)
            (folder/"gtk-dark.css").write_text(body)
        self.settings, self.gnome, self.style = Settings(), Gnome(), Style()
        self.providers = []
        self.pending = []
        gtk = SimpleNamespace(
            Settings=SimpleNamespace(get_for_display=lambda _: self.settings),
            IconTheme=SimpleNamespace(get_for_display=lambda _: SimpleNamespace(
                get_theme_name=lambda: self.settings.get_property("gtk-icon-theme-name"))),
            CssProvider=Provider, get_minor_version=lambda: 22,
            css_parser_warning_quark=lambda: "warning",
            STYLE_PROVIDER_PRIORITY_APPLICATION=600,
            StyleContext=SimpleNamespace(
                add_provider_for_display=lambda _, p, priority: self.providers.append((p, priority)),
                remove_provider_for_display=lambda _, p: self.providers.remove((p, 600))),
        )
        adw = SimpleNamespace(StyleManager=SimpleNamespace(get_for_display=lambda _: self.style))
        source = SimpleNamespace(lookup=lambda *_: self.gnome)
        gio = SimpleNamespace(SettingsSchemaSource=SimpleNamespace(get_default=lambda: source),
                              Settings=SimpleNamespace(new_full=lambda *_: self.gnome))
        glib = SimpleNamespace(Error=RuntimeError, quark_to_string=lambda q:q,
                               idle_add=lambda cb, *args: self.pending.append((cb,args)))
        self.updates = []
        self.controller = DesktopAppearance(gtk, adw, gio, glib, object(), self.updates.append,
                                            roots=[self.root], desktop="ubuntu:GNOME")
        self.addCleanup(self.controller.close)

    def test_selected_css_icons_live_and_cleanup(self):
        c = self.controller
        self.assertEqual(c.status["appearance"], "GTK4_CSS_LOADED")
        self.assertEqual(c.status["effective_icon_theme"], "Papirus")
        self.assertEqual(len(self.providers), 1)
        self.style.dark = True
        self.style.emit("notify::dark", None)
        self.assertTrue(c.status["stylesheet"].endswith("gtk-dark.css"))
        self.gnome.select("icon-theme", "Breeze")
        self.assertEqual(c.status["effective_icon_theme"], "Breeze")
        self.assertEqual(len(self.providers), 1)
        self.gnome.select("gtk-theme", "Adwaita")
        self.assertEqual(c.status["appearance"], "NATIVE_LIBADWAITA")
        self.assertEqual(self.providers, [])
        self.gnome.select("gtk-theme","Custom")
        self.style.high=True
        self.style.emit("notify::high-contrast",None)
        self.assertEqual(c.status["appearance"],"HIGH_CONTRAST_NATIVE")
        self.assertEqual(self.providers,[])
        c.close()
        self.assertFalse(self.gnome.handlers)

    def test_missing_invalid_warning_and_deferred_error(self):
        c = self.controller
        self.gnome.select("gtk-theme","Missing")
        self.assertEqual(c.status["appearance"],"GTK4_CSS_NOT_FOUND")
        self.assertEqual(self.providers,[])
        self.gnome.select("gtk-theme","Broken")
        self.assertEqual(c.status["appearance"],"GTK4_CSS_REJECTED")
        self.assertEqual(self.providers,[])
        self.gnome.select("gtk-theme","Deprecated")
        self.assertEqual(c.status["appearance"],"GTK4_CSS_LOADED")
        c.provider.emit("parsing-error",None,SimpleNamespace(domain="error"))
        self.assertEqual(len(self.pending),1)
        cb,args=self.pending.pop()
        cb(*args)
        self.assertEqual(c.status["appearance"],"GTK4_CSS_REJECTED")
        self.assertEqual(self.providers,[])


@unittest.skipUnless(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"), "GTK4 display unavailable")
class RealGtkTests(unittest.TestCase):
    def test_real_provider_and_icon(self):
        import gaming_manager_desktop as desktop
        desktop.init_gtk()
        Gtk, Adw, Gio, GLib, Gdk = desktop.Gtk, desktop.Adw, desktop.Gio, desktop.GLib, desktop.Gdk
        display = Gdk.Display.get_default()
        self.assertIsNotNone(display)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"Fixture"/"gtk-4.0"
            folder.mkdir(parents=True)
            (folder/"gtk.css").write_text("button { padding: 8px; }")
            # Temporarily inject a fixture theme selection in this test process.
            # No dconf writes, no global theme or icon changes.
            with patch.object(DesktopAppearance,"preferred",lambda _,key:"Fixture" if key=="gtk-theme" else ""):
                c = DesktopAppearance(Gtk,Adw,Gio,GLib,display,roots=[Path(tmp)],desktop="")
                try:
                    if not c.style.get_high_contrast():
                        self.assertEqual(c.status["appearance"],"GTK4_CSS_LOADED")
                    theme = Gtk.IconTheme.get_for_display(display)
                    image = desktop.themed_image("folder-symbolic")
                    self.assertEqual(image.get_icon_name(), resolve_icon(theme,"folder-symbolic"))
                    # Validate actual GTK parser, with never-installed user CSS.
                    bad=Path(tmp)/"bad.css"
                    bad.write_text("button { -gtk-outline-radius: 2px; }")
                    diagnostic=diagnose_user_css(Gtk,GLib,bad)
                    self.assertEqual(diagnostic["status"],"INCOMPATIBLE")
                    self.assertGreater(diagnostic["errors"],0)
                    self.assertIn(str(bad),diagnostic["sources"])
                finally:
                    c.close()


if __name__ == "__main__":
    unittest.main()
