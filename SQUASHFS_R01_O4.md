# R01-O4 — native direct dmsetup lifecycle for MASTER NG

Base: bb38062ab3ee50c81da562ccefdc924aac890cd1 (21).
Operator R01-N Ubuntu: 3975 tests, 39 skipped, no failures.
R01-O1/O2/O3 MASTER NG evidence (kernel 4.9.269 aarch64):
- dmsetup 1.02.197, driver 4.35.0, verity target 1.4.0.
- veritysetup absent; module dm_verity loaded with modprobe.
- RO LOOP data/hash, exact format-1 SHA256 table, verified device SHA256 PASS.
- Corrupted synthetic data read refused with EIO, target status C.
- Both tests released their mappings and preserved Tvheadend, Cloud and mounts.

## Consumer
No veritysetup dependency, private FUSE implementation, new daemon or firmware
change. The producer still uses veritysetup to generate/verify trees. The
consumer constructs only a fixed geometry table from authenticated descriptor /2,
using two explicitly owned read-only loops. No optional target flags. On demand,
load dm_verity only if the target is missing. Confirm the exact table, both
backing paths, loop geometry and mapper identity before mounting.

Keep the data loop receipt in the private per-reservation work directory
before creating the mapper. Normal cleanup unmounts, removes the exact mapper,
then detaches owned loops without force; wait at most two seconds for asynchronous
kernel retirement. Recovery proves the mapper's identity, table and mount before
removal; refuse ambiguous or unreceipted data loops. A crash between attaching a
data loop and committing its receipt is deliberately operator-recovery HOLD.
No automatic detach of an unknown image loop. The signed tree, cache reservation,
session fencing, mount proof, media protection and existing IPC remain unchanged.

## Operational topology
The permanent gaming slot3 service owns rclone VFS and its persistent cache;
the selected signed profile is applied through its existing managed start.
Do not mount Galaxy manually under /storage/roms/ports or keep the prior
experimental loop or rclone drop-in. The verified game volume is intentionally
session-scoped, not a permanent mount in the local library. Cloud prepares it,
EmuELEC consumes it, and Cloud retires it at game exit. The VFS cache persists.
The experimental pilot authorization remains boot-bound until physical
qualification, not a permanent production grant.

## Validation / deployment
Run the exact published source regression with the isolated validator:
`bash tools/validate-squashfs-r01-o4.sh <commit-sha>`.
Development targeted: 127 tests, 118 passed, nine skipped; the new integrated code has not been
run in the physical NG session. O2/O3 qualify the primitive, not this integration.
Then install the experimental ZIP only on idle MASTER NG. Stage the signed
descriptor and hash tree via tools/gaming_squashfs_master.py, then activate
the existing managed slot3 profile using the official slot ownership flow.
No credentials, saves, catalog, firmware, EmuELEC, Gaming Manager or multimedia
mount changes. No addon publication. Production and NE physical HOLD.

IPC ACK: no schema or operations change from R01-K6/N. Existing exact
native-squashfs/1 negotiation and session identity, progress, cancel, release,
reconciliation and USB_REQUIRED behavior remain authoritative.
