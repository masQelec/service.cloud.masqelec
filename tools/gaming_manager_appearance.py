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


def resolve_icon(theme, name):
    """Resolve each candidate separately; GThemedIcon reorders mixed names."""
    return next((candidate for candidate in icon_names(name) if theme.has_icon(candidate)),
                "image-missing")


def themed_image(Gtk, Gdk, name):
    display = Gdk.Display.get_default()
    image = Gtk.Image()
    connection = []
    def update(theme):
        image.set_from_icon_name(resolve_icon(theme, name))
    def realize(widget):
        theme = Gtk.IconTheme.get_for_display(widget.get_display())
        update(theme)
        connection.append((theme, theme.connect("changed", update)))
    def unrealize(_widget):
        for theme, handle in connection:
            theme.disconnect(handle)
        connection.clear()
    if display is not None:
        update(Gtk.IconTheme.get_for_display(display))
    image.connect("realize", realize)
    image.connect("unrealize", unrealize)
    return image


def user_gtk_css(home=None, env=None):
    home = Path.home() if home is None else Path(home)
    env = os.environ if env is None else env
    root = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
    if not root.is_absolute():
        root = home / ".config"
    return root / "gtk-4.0/gtk.css"


def css_origin(section, fallback):
    file = section.get_file() if section is not None else None
    return (file.get_path() or file.get_uri()) if file is not None else str(fallback)


def diagnose_user_css(Gtk, GLib, path=None):
    """Read-only parser diagnostic; never attach this provider to a display."""
    path = user_gtk_css() if path is None else Path(path)
    result = {"path": str(path), "resolved": "", "status": "ABSENT", "errors": 0, "sources": []}
    if not path.is_file():
        return result
    result.update(resolved=str(path.resolve()), status="PARSED")
    provider = Gtk.CssProvider()
    def error(_provider, section, exc):
        if exc.domain != GLib.quark_to_string(Gtk.css_parser_warning_quark()):
            result["errors"] += 1
            origin = css_origin(section, path)
            if origin not in result["sources"] and len(result["sources"]) < 20:
                result["sources"].append(origin)
    provider.connect("parsing-error", error)
    try:
        provider.load_from_path(str(path))
    except (OSError, GLib.Error):
        result["status"] = "UNREADABLE"
    if result["errors"]:
        result["status"] = "INCOMPATIBLE"
    return result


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
        self.css_errors = 0
        self.css_sources = []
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
            self.css_errors += 1
            origin = css_origin(_section, path)
            if origin not in self.css_sources and len(self.css_sources) < 20:
                self.css_sources.append(origin)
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
            self.css_errors = 0
            self.css_sources = []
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
                    self.path = path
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
            "selected_css_path": str(self.path) if self.path is not None else "",
            "css_errors": self.css_errors,
            "css_error_sources": list(self.css_sources),
            "user_css_present": user_gtk_css().is_file(),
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
