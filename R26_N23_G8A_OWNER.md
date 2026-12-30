# R26-N23-G8A — native reservation owner candidate (HOLD)

Base Cloud G7 61280f29679ec7a6cb4b75537b41a5c7c7877689.
EmuELEC E2 84f808d9e50a3f06239ffcc77dca3d7f9c8b4a3b.
Ubuntu G7 real signed activation PASS: 3490 rows / 3489 ROM rows,
revision 17, generation 235b7db14b291f3e43e9214faf177cffd5a8e091c1e9693a81c4c8e44b4816c8.
No new signing, inventory enumeration, device or distribution write.

## Implementation and boundaries
- Internal Direct.native_candidate() owner reuses mixed-work, admission,
  mixed GAME and VIEW journals, download pause and interface fences.
  Public IPC deliberately still denies native-tree/1; no grant.
- Native selection verifies embedded envelope and revision against pinned
  generation; no payload is opened in prepare by the owner.
- Existing projection worker dispatches native journal to VerifiedTree:
  metadata before attach, bytes only RUNNING, signed whole-file SHA256,
  bounded anonymous LRU and existing mount receipts. No new daemon.
- Candidate synchronous prepare, PREPARED/OFFERED/RUNNING, exact identity
  on replies, lease renewal on RUNNING polling, terminal replay, revoke
  before cleanup, retain journal on uncertain cleanup. Current boot reconcile
  requires restored Kodi and exited game. Historical cross-boot path remains
  the existing generic historical-recovery/1 absence proof, not reimplemented.
- Mount descriptor checks root /, exact source and mount ID, RO/noexec/
  nosuid/nodev, no alias/submount in host mountinfo. Existing game_unit
  checks systemd and cgroup invocation. This is NOT yet the complete
  process namespace / PID attachment proof promised to E2.
- Direct legacy prepare, handoff, status and cancel cannot consume the native
  journal. Ordinary paths and response shapes otherwise unchanged.

## Evidence
Python unit tests in isolated lab; accredited inventory SHA256
3fc50e81c9ca4e02c8ec6347cb2b6884eddb1d4dc1320ca5fb112334dcad4ed3 used
without rescanning. Native group 42 tests (41 pass, 1 FUSE skip); new
legacy ownership test added after that run, native owner group rerun
8/8 PASS. Mixed 8, IPC 18, download 47, direct 17, historical 12, R31 10,
backend catalog 3 all PASS. No physical mounts created in this lab.

## Remaining G8 gates
No public capability or operational runtime claimed. Complete asynchronous
prepare/cancel within IPC deadlines (current candidate start is synchronous),
view negotiation and native row admission, process namespace and per-client
attach proof, watchdog for stalled remote reads / worker disappearance,
cache filesystem isolation and reservation versus DVR/free capacity
(profile cache is a candidate placement only), combined E2 fixtures and
real FUSE NG qualification. Keep legacy historical recovery tests; exercise
actual native FUSE absence after reboot. Test NE separately. No installation,
production, USB native download or real commercial game execution authorized.

Ubuntu: run test_r26_native_owner.py, and affected suite with
NATIVE_INVENTORY pointing to the existing accredited JSON.
Do not start a systemd projection or modify the device.
