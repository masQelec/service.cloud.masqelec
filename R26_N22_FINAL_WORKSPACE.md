# R26-N22-FINAL — persistent workspace and recovery

Base for installation: e0a085838a8fb9c834099f3d540be23914a6771c.
Only Ubuntu producer tools/tests; no device consumer changes.

- One active-library.json in the existing permanent state
  ~/.local/state/masqelec/gaming-manager. Its full snapshot (signed base,
  generation, candidate location, database, distribution and public key) is
  replaced atomically only after validation. A corrupt pointer is not ignored.
- Opening the GUI restores the active candidate. The worker activates successful
  manual edits even after the GUI closes. A stale job cannot overwrite another
  generation; older results remain in their job directories.
- Explicit result activation (catalog, selected scraping, seal, publication and
  SQLite results) compares the workspace snapshot taken at enqueue time.
  Historical results are not silently restored. Signing/publication still require
  the pre-existing explicit authorization and cryptographic contracts.
- Recovery copies just the selected known candidate and SQLite backup into the
  permanent state, verifies 3489 identities and the ten title corrections, and
  retains all original histories. Does not replay old commands.
- Withdrawal review uses two direct read-only inventory scans bound to the same
  account; it works with a RW FUSE mount. It DOES NOT delete resources, produce
  tombstones or change either catalog. Real deletion remains blocked until a
  signed withdrawal protocol, download/1 dependency closure and historical
  consumers are addressed.
- Existing incremental imports, archives, selected scraping, signed download
  manifests and batch resumption are preserved. No new scraper requests, keys,
  production paths or releases are involved in validation.

The installation script uses the existing FIX1 checkout and permanent state,
without touching the dirty Cloud 21 checkout or Skyscraper master. It checks and
refuses old pending work rather than replays it. Existing job histories remain
in their original states; they are not merged into the active queue. The original
unsigned candidate, old launchers and unit files are retained. The stable service
and launcher replace version-numbered services only after migration is validated.
The real GUI, mount transition, and publication require separate physical checks.

## Optional mount transition (operator action)

gaming_manager_mount.py --confirm-no-writers uses the existing gaming-cloud.service
and the existing crypt config/mount directory. It only accepts the qualified
known argv grammar, a matching service PID, identical mount/direct inventories
and no observed dirty VFS metadata, then stops the mount normally and rechecks
the cache. A new named drop-in switches to RO/cache-off; the original unit,
rclone config and cache are untouched. It verifies account binding and direct
inventory after restart and attempts to restore the previous unit if a check
fails. Close file managers/importers and exclude all external writers first;
the cooperative lease cannot exclude other OneDrive clients. This action was
not executed on a real mount in the local test environment. No payload writes.
