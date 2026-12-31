# PACK-R02-B1 — disposable verified cache (experimental HOLD)

Base branch 21: 80807361e219b5c0ba3b3cbf8f4ca41acd3625eb. Source-only
increment, no addon publication. MASTER reports fluid gameplay through local
PACK after a FUSE correction. The actual branch still has `direct_io=True` in
`gaming_projection.py`; do not build/install a full ZIP from this base over the
working device until the physical R02-A source is recovered and consolidated.

## Changes
The persistent cache is disposable transport data, not a lifecycle journal.
Previously every 1 MiB block imposed two synchronous fsync calls (file and
parent directory) on the foreground read path, up to 64 per 32 MiB group.
Now close + atomic rename publishes a complete block without a device flush.
On startup private incomplete cache blocks are discarded; on hit, size and
SHA256 are mandatory. Damaged blocks are discarded and fetched again through
the authenticated transport; a corrupt remote response or offline miss fails
closed. Permissions, no-follow, one-writer lock, capacity/reserve, full signed
file hash, journal/mount checks and the 128/512 MiB limits remain unchanged.
Phase-specific hash/disk read/disk write time metrics are emitted through
existing MQPACK_METRICS and MQPACK_G1_LIVE logs.

No weakening of the signed file check or admission and no changes to ROM,
FUSE, native-tree IPC, EmuELEC, saves, catalogues or Gaming Manager. Cache data
can be lost after a power cut and downloaded again; no durability guarantee
for cache blocks is needed. Journals and saves are not cache data.

## Verification
Targeted PACK, native and lab tests on Linux host; FUSE device unavailable.
Host 32-block write microbenchmark (5 runs each): median old 19.4 ms, new 20.0
ms. No speed gain demonstrated on this host filesystem; verify on NG eMMC and
OneDrive. Scope is eliminating blocking durability syscalls and making the
cache recoverable, not claiming physical performance acceptance.

## Next
Recover the exact R02-A projection/launcher integration physically tested on
MASTER and reconcile it with branch 21. Then run remote and repeated remote
PACK tests through the same FUSE path, including the problematic scene, audio,
saves and resource retirement. Do not remove mount/lease/source authentication
or full signed file hash without an agreed authenticated range-map contract.

## B2 — buffered FUSE for the existing PACK pilot
The seven files exported from physical MASTER match the G1 source byte for
byte (the projection still had direct_io=True). Fluid local gameplay is an
operator observation, not proof of mmap. B2 introduces the actual scoped
read-only buffered mode only for the existing boot-bound PACK pilot. Ordinary
ROM and loose native projections retain their existing direct_io policy.
A successful verified open and running-session fence precede the first page;
keep_cache retains only immutable authenticated data from the same reservation.
Kernel readahead up to 1 MiB is split into verifier-sized chunks (128 KiB), with
exact EOF and final authorization. No writeback or writable shared mapping.

Kernel page cache can answer a read or a mapping without calling Python. It
cannot promise retroactive revocation of already-delivered bytes. Revocation
is therefore a lifecycle boundary: existing independent Fence/watchdog posts
projection fault; NativeOwner status rejects faulted descriptors; the current
EmuELEC CloudNativeSession polls check_running and stops the game in finally.
Cleanup retains the existing proof of consumer exit. No separate stop service,
IPC, or new production grant. This cooperation must be physically exercised
on the installed consumer, including disconnect and game exit, before release.
The current GitHub EmuELEC source was read only, not modified.

B2 adds synthetic flags, large read, fault and exit-proof tests and an actual
kernel mmap regression (read-only shared mapping, write denial) for Ubuntu/NG.
Current host has no /dev/fuse: physical tests remain pending. The 361 tracked
addon files match the remote branch base before modifications. The experimental
ZIP must be installed only on MASTER NG, with Kodi/TVH/mount preservation checks;
production and clients remain HOLD.
