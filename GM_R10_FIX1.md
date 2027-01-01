# GM-R10-FIX1 — Ubuntu rclone executable binding
Baseline: 2e5bf477395c665b055b6b7126eb0b5e1b19169e, branch 21.

The live Ubuntu mount uses /usr/local/bin/rclone (1.76.1), not the old
/usr/bin/rclone (1.60.1-DEV). The producer must use the live executable,
not select a different installation because of PATH or version ordering.

- Shared resolver allows administrator-controlled /usr/local/bin/rclone and
  /usr/bin/rclone installations (including protected canonical targets):
  root ownership, executable regular file, protected parent directories,
  no setuid/setgid or group/world write. Compare actual /proc/PID/exe
  inode/stat identity, not argv[0]. A replaced executable fails closed.
- Discovery requires a single exact same-UID mount command and verifies
  process start, read-only flag, current mount ID, backend, config permissions,
  account fingerprint, cache settings and environment rules. Distinguishes
  no process, ambiguity, untrusted binary, permission error and changed process.
- Bind canonical executable and identity into the existing Binding; direct
  reads, imports, qualification and signing/publication scans share it.
  Existing account/config checks and import/write authorization unchanged.
- Unmounted local lab adapters and the separate dormant C07 supervisor use
  the protected installed binary resolver (local install first). The old
  standalone C07 supervisor, if ever deliberately reinstalled, must include
  the companion resolver module in the same directory. No deployment or
  activation of that supervisor is part of this fix.
- Existing RO/RW transition remains explicitly authorized; recipe and rollback
  use the bound binary and check its identity; no transition is required or
  executed by this fix. Separate historical reader/OAuth/firmware and MASTER
  lab tools are outside the active producer binding and unchanged.

Offline validation: bash tools/gm_r10_fix1_validate.sh /path/to/original-E6.zip.
On Ubuntu run the candidate's gaming_manager_mount.py --inspect-owner as the
normal user to verify the real owner (system or user), executable and mount
without changing it. The existing stable-cache and inventory requirements
still apply; this fix is not authorization to sign or publish.

No real mount, service, editorial database, production credential, MASTER,
EmuELEC or Skyscraper changes. Publication remains HOLD.
