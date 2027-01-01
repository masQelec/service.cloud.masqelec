# GM-R11-FIX2

- The GUI confirms the exact reviewed plan, its SHA-256, external writer
  exclusion and the scoped synthetic OneDrive probe in one prompt. No ID
  input. The durable queue snapshots the approved plan as before; old
  commands with a manual probe remain readable.
- The worker verifies mount/account/cache stability and local/direct
  inventory agreement, then runs the existing isolated R26 probe
  (write, direct hash, collision protection, promotion and safe cleanup).
  A private per-plan journal records the probe ID before remote writes.
  Interrupted probes resume only their known namespace/account; completed
  proofs are not reused as fresh qualification. No production transfer
  starts unless the probe and normal ImportRemote/execute gates pass.
- Icons are resolved individually in regular, symbolic, missing order;
  GtkImage refreshes on IconTheme.changed while realized, with disconnect
  on unrealize. This avoids GThemedIcon's automatic name reordering.
- The selected GTK4 provider records rejected CSS sources. Smoke also
  parses the system user's GTK4 CSS separately without installing it,
  reports actual path (including symlink resolution), errors and sources.
  Existing user CSS is never overwritten, removed or disabled. A rejected
  optional provider is not applied; completely native visuals are not
  guaranteed if existing user CSS is itself incompatible.
- Validation uses local synthetic rclone only, no OneDrive access, real
  import, signing, publication or service/mount reconfiguration. The
  Ubuntu integration checks GTK4 on GNOME and the existing catalog pointer,
  job/plan/seal records, database bytes and mount/worker identity.
