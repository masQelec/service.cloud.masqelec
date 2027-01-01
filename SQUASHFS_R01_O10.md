# R01-O10-C — MASTER NG performance candidate (2027-01-01)

Base: ab536fc0eb31edee2d06423eaf406afc12ccf97c (21, Cloud 2.3.43 R01-O8).
O9 physical: persisted authorization recovered on reboot, exact VFS profile,
full cache 3,385,466,880 bytes. EmuELEC 1.0.54 R33-FIX1: warm 512 MiB
preparation 27 s, controllers ~2 s, both initial cinematics fluent, voluntary
exit code 0 and normal EmulationStation return. One startup navigation
fallback occurred before the successful trial; its cause is not established.

## Changes
- Warm VFS detection is an optional read-only scheduling hint, for exact
  cache path under the qualified slot3 mount, stable private-owned regular
  files, exact size and observed rclone size/mtime fingerprint, complete clean
  range and sufficient allocated blocks. Missing/unknown/changed metadata
  does not grant anything. No reads from the private cache payload.
- Warm preloading groups adjacent signed ranges (up to 8 MiB per kernel
  read), preserves order, required bytes, complete before/after fences,
  short-read rejection and cooperative cancellation. Cold remains 4 MiB.
  This halves read/guard pairs only for adjacent warm ranges; timing is not
  yet physically measured. Cancellation remains bounded between reads,
  not a guarantee of interrupting blocked kernel I/O.
- Complete warm cache can suspend speculative remainder reads, reported as
  PAUSED with zero rate; it is checked again each worker cycle and a lost
  hint resumes ordinary background flow. Bytes verified retain their
  per-session meaning; never mark COMPLETE based on rclone metadata.
  Actual game reads always traverse the existing verified mapper.
- Positive game attachment uses two full systemd active-unit snapshots
  around namespace and PID membership proof instead of repeating the
  standard two-snapshot probe. Custom probes and negative exit proofs
  remain unchanged. Slot3 positive membership also avoids a global scan.
- During background pacing, live identity/lease/revocation is checked on
  every wait iteration; complete mount/route/space checks still run before
  and after each read, and during pacing at a 0.5 s sampling interval.
  Signed rate and foreground/media/pressure limits remain unchanged.
- Projection status requires exact dm-verity V for the exact mapper and
  size. Corruption/unknown status blocks instead of concealing corruption.
- Persistent VFS ownership, signed authorization, read-only/noexec/nosuid/
  nodev, recovery receipts, service boundaries and cache floor preserved.

## Coordination and gates
No IPC schema/lease change. EmuELEC may use the previously agreed 1 s
PREPARING, 5 s RUNNING with incomplete verification, 10 s RUNNING only
with authenticated COMPLETE and exact total verified; immediate local
incident/exit, bounded retry within the existing lease. PAUSED is not
COMPLETE, even for warm cache. Installed EmuELEC still polls ~1 s.
Keep full-size conservative storage admission: VFS metadata is not a
pinned allocation guarantee. No deduction of warm bytes for free space.

Cold profile has adaptive=false and empty priority_blocks. Do not edit
signed config locally. A cold physical trace of both cinematics and new
signed producer profile are needed before qualifying adaptive cold playback.
No new cache, protocol, service, backend, branch, EmuELEC/Gaming Manager
change, or client release. MASTER NG physical validation, exact Ubuntu
full regression and package remain pending. NE and production HOLD.

Focused regression: 199 tests, 24 skipped, no failures or errors in
development workspace. Exact remote baseline verified for changed files.
