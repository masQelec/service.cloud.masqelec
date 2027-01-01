# GM-R11-FIX1 — GNOME appearance

No hardcoded Yaru or accent color was found. Libadwaita supplies its own
styles, distinct from GTK3/GTK4 themes. R11 also explicitly requested
symbolic icons, so an icon collection with primarily regular icons could
appear unchanged.

- Read GNOME's selected GTK/icon themes through Gio.Settings, never write
  to dconf. On GNOME/Wayland only synchronize a different icon setting
  inside the running application.
- Use named GIcons (regular first, symbolic fallback), including the missing
  cover art; GtkImage updates when the display's icon theme changes.
- For selected custom themes, discover installed GTK4 CSS under XDG theme
  directories and ~/.themes. Load it as an application-local CSS provider
  below the user's CSS priority. Honor light/dark variants, change theme
  live and remove obsolete providers. Never copy or link CSS into
  ~/.config/gtk-4.0, use GTK_THEME, or modify global settings.
- GTK3-only, missing or rejected GTK4 CSS retains native libadwaita. High
  contrast always retains native styling. Native color scheme/accent
  remain driven by Adw.StyleManager. A custom CSS may override those
  colors; loading it does not certify complete libadwaita compatibility.
- Settings now reports selected theme, effective icons and CSS status.
  Full visual equivalence with a GTK3-only theme is not possible here.

Tests: synthetic controller, stylesheet lookup, preference changes, fallback
and cleanup; real GTK4 provider and application smoke run in the Ubuntu
GNOME session. No backend, signing, publishing, service or catalog changes.
