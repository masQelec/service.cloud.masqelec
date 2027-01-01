# GM-R11 — Gaming Manager Premium / FIX3

Single GTK4 + libadwaita frontend, using the existing desktop entry and
`tools/gaming_manager_desktop.py`. No Tk/ttk fallback. Ubuntu target is
GTK 4.22 / Adw 1.9 / Python 3.14; native file chooser, symbolic icons and
system light/dark theme. Sidebar, paged list/grid with verified thumbnails,
library detail, import plan, catalog, task log and settings. Existing worker
continues to own all durable requests.

- Normal signing uses the persisted directory, defaulting to
  `~/.local/share/masqelec/gamingcloud/keys`. Validate ownership, 0700,
  private-key 0600, no symlinks, existing public pin and matching Ed25519
  public key. No private bytes are persisted by the frontend. The historical
  real-seal helper now uses the same setting. Signing is still explicit.
- A signed local candidate is shown only after checking successful job,
  exact generation, real Git parent, signature, resolver and native manifest.
  Remote publication is checked separately, on request, against Git objects
  available locally. No automatic activation or publishing.
- Editor closes only after DONE and the active pointer matches its job result
  and generation. Otherwise the form stays open.
- Editorial batches are rediscovered from persisted successful/reviewable
  scrape job receipts bound to the exact active workspace. Additional saved
  batches can be specified once in settings; backend checks their hashes,
  resource revisions and conflicts. Historical batches are NOT blindly replayed.
- Ports are populated by native identities in the active library. Profile and
  evidence requests are bound to selected port identity/revision. Existing
  legacy native signing and integrity pilot remain Galaxy-only, visible only
  for that port. No new native-manifest schema or Galaxy build is introduced.
  New profiles remain local drafts and NG/NE stay separate.
- LAN settings and probe reuse R08; no transport configuration is provisioned.
- Persistent queue and SQLite contracts unchanged; no worker restart needed.
  Integration validates the known signed rev18 object, active generation,
  SQLite hashes, mount and service PIDs before/after. An explicit real desktop
  smoke is required before fast-forward; run from GNOME rather than SSH.

Tests run in source workspace: targeted backend and synthetic regressions;
actual GTK4/Adw runtime is not installed there. Ubuntu integration runs the
native GUI regression and actual active-library smoke before merging.
