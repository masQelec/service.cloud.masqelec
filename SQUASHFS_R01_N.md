# R01-N — consolidated MASTER NG experimental candidate

Base: db7dd574f960a7601e95a2e00f7fa01c271ad040 (branch 21).
Operator R01-L/M Ubuntu PASS: 174 tests, 19 skips, zero failures;
GamingCloud active. Previous K2B–K6 warm verified 512 MiB 1.47 s.
Earlier Ubuntu cold 48.45 s, warm 1.72 s. Those are not NG gameplay
benchmarks.

## Runtime integration
The native SquashFS extension remains a boot-bound MASTER NG opt-in.
The existing slot3 mount entrypoint now applies the authenticated per-port
profile when the existing pilot marker is present AND the descriptor,
native envelope and catalogue generation match. It shares the exact
argument policy with the live profile proof. No drop-in or separate
mount daemon, no RC listener, no automatic service restart. Missing,
invalid, stale or unavailable pilot leaves the ordinary read-only slot3
mount available; a SquashFS launch with an incompatible live profile is
refused, not downgraded. VFS full, 6 GiB cache target, 4 GiB floor,
720 h age, 10 s cleaner, buffer 8 MiB; chunk/read-ahead/streams from
the signed profile. No multimedia mount or OAuth changes.

The private stage/disarm helper lives in the addon tools directory.
It verifies the authenticated current catalogue, signed descriptor
and hash-tree, the image path/size on the owned RO slot3 mount, and
requires a recovered Kodi session with no active gaming leases, residual
remote loops or experimental mounts. Marker committed last after
the staged files are reauthenticated. Failed staging cannot grant
execution. Disarm removes only the marker and preserves the cache.
The helper never restarts services or mounts an image. Runtime still
uses the existing async reservation owner, dm-verity volume and
life-cycle/attach proof from K6. Physical tools must actually be
available; no firmware or tool build is bundled or implied.

## Validation
Full development consolidation run initiated on L/M before the final
slot3/staging edits: 3970 tests, 39 skipped, six failures (same names
as the preceding K6 development run: five test_cloud_daemon permission/
socket failures and test_gaming_catalog_runtime socket responsiveness).
No new failure observed in that run. It is not a full PASS for R01-N.
Final targeted regression: 76 tests passed, zero skips or failures,
including exact VFS options, absent/invalid pilot, authenticated pin,
oversize refusal and atomic marker-last staging. Ubuntu full run must
pass before experimental installation. General suite is never marked
PASS by suppressing known failures. No device activation performed.

Run after pulling the exact published R01-N revision, using the host
Python environment already used successfully for Cloud regression:
```bash
bash tools/validate-squashfs-r01-n.sh "$(git rev-parse HEAD)"
```
The script extracts an exact Git archive to an isolated temporary
directory, runs all tests, checks the existing Ubuntu GamingCloud service,
and emits the log path. It does not publish or install the addon.

## MASTER NG plan (HOLD until Ubuntu qualification)
1. Record the installed addon ZIP/source, existing deployed service
   PID/mount inventory, hashes of locally supplied descriptor and tree,
   free storage and system tools. Test with Kodi idle, no game/frontend
   session or recordings. Preserve saves and original cloud assets.
2. First run read-only tool inventory: `command -v veritysetup dmsetup
   losetup mount umount`, `uname -a`, `cat /proc/filesystems`,
   inspect `/sys/module/dm_verity` and `/dev/mapper/control`. Loaded
   module absence is not proof of missing firmware support. Missing
   tools or incompatible ABI => HOLD and qualify the NG toolchain;
   do not copy Ubuntu x86 binaries to NG.
3. Clear old laboratory SquashFS/LOOP and temporary slot3 overrides only
   by the prior authenticated recovery/retirement procedures. No force
   or lazy unmount, no blanket deletion, no active session. Do not have a
   USB/LOCAL Galaxy duplicate when qualifying CLOUD. Inspect
   `systemctl cat masqelec-gaming-slot3.service` for prior experimental
   overrides. Install the verified source ZIP experimentally, retain
   previous deployed ZIP, restart only Cloud via existing guarded update
   procedure if required. Do not enable a pilot yet.
4. Transfer only the signed descriptor and verity tree from the Ubuntu
   accredited J8B/K6 lab, not a private key. Use root-owned protected
   files (0600); validate the SHA256 against the Ubuntu original.
   From installed addon directory:
```bash
export PYTHONPATH=/storage/.kodi/addons/service.cloud.masqelec
cd "$PYTHONPATH"
/usr/bin/python3 tools/gaming_squashfs_master.py check \
   --descriptor /storage/squashfs-r01/descriptor.json \
   --sha256 <DESCRIPTOR_SHA256_FROM_UBUNTU> \
   --tree /storage/squashfs-r01/galaxy.verity
```
   HOLD if any check blocks; no manual journal removal. Only after explicit
   authorization and check PASS, repeat with `stage --authorize-device`
   instead of `check`. The stage does not restart slot3. A separately
   authorized, safely idle slot3 stop/start via its existing managed
   ownership functions is needed to apply options; no global restart.
   Check exact live options and unchanged multimedia mount IDs/TVH PID
   before EmuELEC negotiation. Do not start a game unless native-squashfs/1
   is actually granted and all integrated EmuELEC checks have passed.
5. Measure cold/warm prep, foreground scene and audio quality, cache
   coverage/rate, CPU/iowait, mmap, cancel, storage refusal, return to
   frontend/Kodi, save continuity, offline/online interruption and recording
   priority. Verify mapper/loops/lease absent after legitimate release;
   cache persists. NE not physically certified.
6. Rollback: exit game normally, recover/reconcile officially, prove
   no session/projected mount/loop. Run helper `disarm --authorize-device`
   (no descriptor required) then controlled slot3 stop/start to ordinary
   options if needed. Restore previously validated addon only if required.
   No deleting saves, rclone cache metadata, remote files or session journals.

## ACK for EmuELEC
Effective contract remains SQUASHFS_R01_K6.md with R01-L/M and this
operational clarification. Existing socket/transport and operation set
unchanged. Exact ordered extensions ["native-tree/1","native-squashfs/1"];
capabilities result OK and DM_VERITY must be verified; this is a pilot
grant, not proof the specific image is ready. PREPARING progress,
PREPARED -> OFFERED -> RUNNING; handoff mount proof binds gamedata and
embedded only, not engine/saves. Poll status at 1 s, preserve exact
identity and UUID. CANCELLED/USB_REQUIRED offers existing USB installation;
no silent downgrade. BLOCKED/NATIVE_RECOVERY_PENDING requires reconciliation.
Progress measures session-verified bytes, not Internet transfer. Do not
repeat catalog authentication/rebuild per launch; retain incremental protocol.
No EmuELEC code or Gaming Manager changes from Cloud. Production HOLD.
