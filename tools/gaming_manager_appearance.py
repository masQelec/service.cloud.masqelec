"""Read-only GNOME preferences; process-local GTK4 appearance compatibility.

Libadwaita stays responsible for accessibility, color scheme and accent.
Custom GTK4 stylesheets are best-effort application providers, not libadwaita
themes. Never set GTK_THEME, change GNOME settings or copy/symlink user CSS.
"""
from pathlib import Path
import os


def icon_names(symbolic):
    regular = symbolic.removesuffix("-symbolic")
    return list(dict.fromkeys((regular, symbolic if symbolic.endswith("-symbolic")
                               else regular + "-symbolic", "image-missing")))


def theme_roots(home=None, env=None):
    home = Path.home() if home is None else Path(home)
    env = os.environ if env is None else env
    data = Path(env.get("XDG_DATA_HOME") or home / ".local/share")
    if not data.is_absolute():
        data = home / ".local/share"
    dirs = (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    roots = [data / "themes", home / ".themes", *(Path(d) / "themes" for d in dirs if d and Path(d).is_absolute())]
    roots.append(Path("/usr/share/themes"))
    return tuple(dict.fromkeys(p for p in roots if p.is_absolute()))


def find_stylesheet(name, dark, minor, roots):
    # This is a theme name, never a path. Avoid interpreting user settings as paths.
    if not name or name in (".", "..") or any(c in name for c in "/\\\0") or any(ord(c)<32 for c in name):
        return None
    # Match GTK's version-first lookup, retaining the selected installation's
    # dark variant only when it exists. GTK3-only themes are never loaded.
    for version in range(minor, -1, -1):
        for root in roots:
            base = root / name / f"gtk-4.{version}"
            dark_css, css = base / "gtk-dark.css", base / "gtk.css"
            if dark and dark_css.is_file():
                return dark_css
            if css.is_file():
                return css
    return None


class DesktopAppearance:
    """One controller per desktop window, with explicit provider cleanup."""
    def __init__(self, Gtk, Adw, Gio, GLib, display, changed=lambda _status: None,
                 *, roots=None, desktop=None):
        self.Gtk, self.GLib = Gtk, GLib
        self.display, self.changed = display, changed
        self.roots = theme_roots() if roots is None else roots
        self.settings = Gtk.Settings.get_for_display(display)
        self.style = Adw.StyleManager.get_for_display(display)
        self.gnome = None
        self.connections = []
        self.provider = None
        self.provider_key = None
        self.result = "NATIVE"
        self.closed = False
        self.refreshing = False
        self.status = {}
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "") if desktop is None else desktop
        if "gnome" in desktop.lower().split(":"):
            source = Gio.SettingsSchemaSource.get_default()
            schema = source.lookup("org.gnome.desktop.interface", True) if source else None
            if schema:
                self.gnome = Gio.Settings.new_full(schema, None, None)
                for key in ("gtk-theme", "icon-theme"):
                    if schema.has_key(key):
                        self.watch(self.gnome, "changed::" + key)
        self.watch(self.style, "notify::dark")
        self.watch(self.style, "notify::high-contrast")
        self.watch(self.style, "notify::accent-color")
        self.watch(self.settings, "notify::gtk-icon-theme-name")
        self.refresh()

    def watch(self, obj, signal):
        self.connections.append((obj, obj.connect(signal, self.refresh)))

    def preferred(self, key):
        if self.gnome is None:
            return ""
        schema = self.gnome.props.settings_schema
        return self.gnome.get_string(key) if schema.has_key(key) else ""

    def remove_provider(self):
        if self.provider is not None:
            old, self.provider = self.provider, None
            self.Gtk.StyleContext.remove_provider_for_display(self.display, old)

    def rejected(self, provider):
        # Parsing can also occur after load_from_path. Drop only the exact
        # rejected provider, not a newer theme selected in the meantime.
        if not self.closed and self.provider is provider:
            self.remove_provider()
            self.result = "GTK4_CSS_REJECTED"
            self.report()
        return False

    def load_provider(self, path):
        provider = self.Gtk.CssProvider()
        fatal = []
        def parsing_error(_provider, _section, error):
            # In PyGObject the GError domain is exposed as its quark string.
            if error.domain == self.GLib.quark_to_string(self.Gtk.css_parser_warning_quark()):
                return
            fatal.append(True)
            if self.provider is provider:
                self.GLib.idle_add(self.rejected, provider)
        provider.connect("parsing-error", parsing_error)
        try:
            provider.load_from_path(str(path))
        except (OSError, self.GLib.Error):
            return False
        if fatal:
            return False
        self.provider = provider
        self.Gtk.StyleContext.add_provider_for_display(
            self.display, provider, self.Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        return True

    def refresh(self, *_):
        if self.closed or self.refreshing:
            return
        self.refreshing = True
        try:
            self.apply_preferences()
        finally:
            self.refreshing = False

    def apply_preferences(self):
        selected_icon = self.preferred("icon-theme")
        # A Wayland portal normally supplies this automatically. If it differs
        # from GNOME's setting, synchronize just this process/display.
        if selected_icon and self.settings.get_property("gtk-icon-theme-name") != selected_icon:
            self.settings.set_property("gtk-icon-theme-name", selected_icon)
        selected = self.preferred("gtk-theme")
        dark = self.style.get_dark()
        contrast = self.style.get_high_contrast()
        key = (selected, dark, contrast)
        if key != self.provider_key:
            self.provider_key = key
            self.remove_provider()
            self.result = "NATIVE_LIBADWAITA"
            self.path = None
            # Adwaita's own scheme and high contrast must not be overridden.
            if contrast:
                self.result = "HIGH_CONTRAST_NATIVE"
            elif selected and selected not in ("Adwaita", "Adwaita-dark", "HighContrast", "HighContrastInverse"):
                path = find_stylesheet(selected, dark, self.Gtk.get_minor_version(), self.roots)
                if path is None:
                    self.result = "GTK4_CSS_NOT_FOUND"
                elif self.load_provider(path):
                    self.path = path
                    self.result = "GTK4_CSS_LOADED"
                else:
                    self.result = "GTK4_CSS_REJECTED"
        self.report()

    def report(self):
        self.status = {
            "selected_gtk_theme": self.preferred("gtk-theme"),
            "selected_icon_theme": self.preferred("icon-theme"),
            "effective_gtk_theme": self.settings.get_property("gtk-theme-name"),
            "effective_icon_theme": self.Gtk.IconTheme.get_for_display(self.display).get_theme_name(),
            "appearance": self.result,
            "stylesheet": str(self.path) if self.path is not None and self.provider is not None else "",
            "dark": self.style.get_dark(),
            "high_contrast": self.style.get_high_contrast(),
            "accent": self.style.get_accent_color().value_nick,
        }
        self.changed(self.status.copy())

    def close(self):
        self.closed = True
        for obj, handle in self.connections:
            obj.disconnect(handle)
        self.connections.clear()
        self.remove_provider()
