# R01-O8 — MASTER NG recovery and performance candidate (2027-01-01)

Base: eda98d00aa35a25c84cbcb2e5b3b0b6952c35c1c, branch 21.
O4-FIX1 Ubuntu full regression: 3983 tests, 39 skipped, PASS (operator).
O5-O7 physical: cold 512 MiB preload reached READY, heavy initial cinematics
stuttered while downloading; rclone used ~89–154% of one core. Full cache
3,385,466,880 bytes, dm-verity V, replay fluid including both cinematics.
After voluntary exit the full VFS range was persisted; no residual mapper or
data loop. Following reboot the cache survived, pilot marker vanished and
native capabilities were refused (NATIVE_CAPABILITY_UNAVAILABLE); ordinary
SNES direct read remained available. No evidence of lost saves or bad content.
EmuELEC's normal-exit message and polling policy remain a separate change.

## Operator authorization
The existing MASTER NG stage tool now writes a private durable
native-squashfs-pilot-v1/authorization-v1 record containing exactly generation,
native manifest digest and signed descriptor digest; no boot ID, credentials
or unsigned profiles. Fresh slot3 mount restores the boot-local marker only
after root/MASTER/NG/tool/kernel and signed catalogue/descriptor verification.
Normal slot3 remains available on failure; no restart, automatic grant to
CLIENT/NE or catalogue publication. If the authenticated catalogue isn't
available when slot3 starts, the mount falls back to the ordinary profile;
after catalogue recovery a controlled slot3 restart is necessary.
Disarm removes durable authorization as well as boot marker, preserves cache.
An old staged descriptor alone is not consent: existing O4 pilots require
one explicit stage with --authorize-device. Do not copy the previous boot ID.
The existing per-reservation hash-tree check, live VFS argument proof,
dm-verity mount proof and conservative reservation/USB_REQUIRED policy remain.

## Performance
Positive RUNNING proof uses exact MainPID systemd cgroup membership
before/after systemd observation instead of scanning all /proc entries.
Attachment retains PID start/namespace, two systemd observations, exact mount
bindings and live membership. EXITED/recovery still scans all processes.
No cross-request reuse of mutable proof, no timeout or IPC wire changes.
Existing timing accumulator now records game-unit, attachment, projection,
receipts and journal phases for native IPC. Adaptive background policy
throttles at CPU >=65% or iowait >=8%, pauses at >=85% or >=15%,
with the existing unconditional protection >=90% or >=20%.
These are experimental local scheduling thresholds, not FPS guarantees.
Signed profile remains the maximum rate/priority/initial-read authority;
no catalogue or profile is silently rewritten.

## Trace and tuning
tools/gaming_squashfs_trace_profile.py converts a saved block_bio_queue trace
for an explicitly identified device into unsigned, ordered 4 MiB priority
blocks (first access order). Run isolated trace with verified device identity,
no speculative reads during measurement, no overflow and entire critical
window captured. Cached page hits may not appear in block tracing.
Candidate is validated=false; no actual Galaxy priority ranges inferred
without a physical trace. Do not mark validated until cold replay of both
cinematics and gameplay succeeds. Existing producer supports priority_blocks,
preload_bytes and signed profile revisions; no new IPC needed.
Actual trace collection/profile signing and physical validation remain pending.

## Evidence and gate
Local targeted consolidated run: 192 tests, 24 skipped, no failures.
Full Ubuntu regression and physical reboot/cold/warm/progress/exit/protection
measurements pending. No new firmware, EmuELEC, Gaming Manager or addon
production release. Keep all existing VFS data. No manual rclone metadata
editing. Existing storage admission is intentionally conservative and may
deny a warm image under low free space; safe coverage-based accounting
needs independent evidence. Production HOLD.
