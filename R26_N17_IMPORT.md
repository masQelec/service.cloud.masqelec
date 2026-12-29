# R26-N17 — Ubuntu GamingCloud import

Development base: Cloud producer `026a71a0a64771c349e4e3cac1bdd220b30e3de9`.
No addon installation, catalogue signing/publication or EmuELEC changes.

## Components

- B: `tools/gaming_producer.py`: read-only inventory delta; keeps existing
  editorial metadata for unchanged resources. Missing entries need approval.
- C/D: `tools/gaming_import.py`: read-only source/destination import plan.
  Schema 2 binds source root, destination root and explicit (or inferred)
  platform. Names are checked against the Cloud resource convention, with
  case collisions, symlinks, personal folders and ambiguous paths excluded.
  Recreate any earlier schema 1 preview before using the transfer engine.
- D: `tools/gaming_import_transfer.py`: exact-plan approval by canonical
  SHA-256, single private state-directory lease, persistent approved plan and
  durable receipt, private source snapshot, direct rclone stage/readback,
  promotion and final readback. A retry rechecks the actual backend, including
  previously completed files. A conflict is never silently overwritten.
  Source files are never removed. Publication is not performed.
- All rows must be eligible NEW/IDENTICAL. Formats with ambiguous dependency
  closure (including archives and disc descriptors/tracks) require review of
  the whole plan. The importer does not certify emulator compatibility.

## Recovery

Job state records are under the chosen private state directory in a directory
named by the plan SHA-256. A verified file is rechecked, not copied again.
A valid staged object can be reused after interruption; an invalid stage or
an existing final with different bytes blocks further processing. Interrupted
local private snapshot files or remote partials are retained for inspection;
do not delete or replace files automatically. Remaining rows are rechecked
on the next execution. No catalogue can be published by this tool.

## Qualification boundary

The shipped adapter is deliberately restricted to the **local rclone backend**
and an isolated lab directory (no named remote, user config or mounted FUSE).
The tests use the real installed rclone binary and synthetic payloads.
Before enabling OneDrive transfers, qualify the exact remote/account and config,
prove the Ubuntu single-writer rule (including VFS pending writes), confirm
remote visibility, rename/immutable behavior and recoverability with authorized
test data. The local test does not prove a distributed atomic no-replace
operation. The eventual manager must use one fixed private state directory
and prevent concurrent external writers; it must not rely on an arbitrary
user-selected journal path for exclusion. The planner still examines the
mount read-only; the live adapter must not certify a write through cached
FUSE data. Keep catalog publication disabled until all imports, resource
revisions, dependencies, editorial and signatures have been verified.
