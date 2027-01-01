# R01-K2-B / K3 / K4 / K5 / K6 — consolidated pilot

Parent d785878eeb957fb46c9adb1051cb7c6e9aa05411. K2-A Ubuntu PASS
reported by operator. Earlier measurements: 512 MiB cold 48.45 s,
warm 1.72 s, persistent ranges 540.5 MiB; K1 warm 1.52 s, J8-B
adaptive/cleanup PASS. These are Ubuntu measurements, not NG guarantees.

## Implementation and boundaries
* The existing backend IPC dispatcher, NativeOwner, mixed-work/admission
  locks, arcade preparation worker and transient projection service own
  the new transport. No alternate socket/daemon, game engine or catalogue.
* Existing authenticated native selection + exact signed SquashFS descriptor
  pinned to catalogue generation and native sidecar. The existing per-target
  signed profile specifies initial ranges and bounded background rate.
* PREPARING is asynchronous; hold the exact DM-verity mapper / RO SquashFS
  mount through handoff and attached game. No Python FUSE in this lane.
  No background reads before RUNNING. No forced unmount or forced mapper
  removal; retain revoked journal on uncertain cleanup. Reconcile under
  existing game-exit and Kodi restoration proof; cross-boot recovery proves
  absence and only retires a matching persistent reservation.
* Slot3 VFS full is the only persistent data cache. Pilot requires current
  slot3 owned RO mount and its view, with dedicated cache. 6 GiB cache target,
  4 GiB minimum free floor plus hash-tree and existing reserve; admission
  conservatively reserves the entire image even if portions are warm.
  USB_REQUIRED means do not start this cloud reservation; no automatic copy
  to USB. rclone limits are not filesystem quotas. Never evict active data
  from Cloud or manipulate rclone's private range metadata.
* Real Kodi process/unit, TVH activity API, FUSE wait queue and CPU/iowait
  observation; unknown pauses speculative work. Initial preload denies
  when media is active or unknown; during RUNNING the signed background
  rate is limited by the adaptive gates. Existing reads cannot be preempted;
  this is not a guarantee of I/O QoS. Faults invalidate launch/status;
  wait for owner-proved game exit before teardown.
* Experimental, root-only, boot-bound, MASTER NG. Existing native-tree and
  normal ROM contracts remain; no default mount changes. NE remains HOLD.
  The physical firmware must provide veritysetup, dmsetup, losetup,
  mount/umount, LOOP, DM verity and SquashFS. Nothing installs them here.

## Effective IPC (for EmuELEC)
Same Unix socket /run/masqelec-cloud-quiesce/gaming-ipc-v1.sock,
same cloud-gaming-ipc/1 frame and transport/1 handshake. No new top-level
protocol or operation. Negotiate gaming-mixed/1 capabilities using:
```json
{"version":"gaming-mixed/1","operation":"capabilities","extensions":["native-tree/1","native-squashfs/1"]}
```
Only use if result OK, exact extensions and native_limits.integrity includes
DM_VERITY. Native limits: readonly=true, cache_bytes=6442450944,
reserve_bytes=4294967296, prepare_timeout_seconds=600, status_poll_ms=1000,
progressive=true. Ordinary capabilities do not imply this pilot grant.
No client-provided path, cache setting, range or free-space claim.

Use the existing session protocol, launch-pause and extended open; request
native view with exact extensions, boot and session. The seven reservation
operations prepare/status/handoff/attach/cancel/release/reconcile require
the same boot, session, library, generation, system="ports", game,
reservation UUID and native object (port_id, variant, resource_revision,
manifest_digest), plus version, operation, extensions. Exact transport and
identity must be reused. No extra fields. Never silently downgrade an
active reservation or generate a new UUID on retry.

| operation | result / meaning |
|---|---|
| prepare | PREPARING immediately when admitted; repeat same identity |
| status | PREPARING, PREPARED, OFFERED, RUNNING, or replay terminal; BLOCKED on invalid/revoked/expired |
| handoff | OFFERED only after PREPARED, with native_projection |
| attach | RUNNING only after exact game instance and namespace proof |
| cancel | before attach and proven EXITED; pending cancellation may return BLOCKED/NATIVE_RECOVERY_PENDING; poll same reservation |
| release | RELEASED after attached game exits and cleanup proves absence |
| reconcile | existing Kodi recovery proof + EXITED, returns CANCELLED/RELEASED |
 
Live replies include progress: phase, bytes_verified, bytes_total,
bytes_required, background_rate (bytes/s). Initial phase VALIDATING:
total/required can be null. PRELOADING, READY, RUNNING, MEDIA, FOREGROUND,
PRESSURE, PRESSURE_UNKNOWN, THROTTLED, PAUSED, COMPLETE are phase values;
RUNNING as progress phase is distinct from reservation result RUNNING.
Progress counts explicitly verified planned block bytes in this session,
not network bytes nor physical allocation. PREPARED is the launch gate,
not COMPLETE; terminal responses may omit progress. Cancellation revokes
first, cleanup may take time. Terminal replay retains identity. Failure
reasons include USB_REQUIRED, SQUASHFS_MEDIA_BUSY, SQUASHFS_VFS_PROFILE,
SQUASHFS_DESCRIPTOR_PIN, PREPARATION_CANCELLED, SQUASHFS_CANCELLED,
SQUASHFS_START_FAILED, SQUASHFS_PREPARATION_FAILED, and
NATIVE_RECOVERY_PENDING (not a successful cancellation). Transport
BUSY_NOT_DISPATCHED may be retried; DISPATCH_UNCERTAIN needs status/reconcile.

native_projection on OFFERED/RUNNING: root
/run/masqelec-j4-<reservation-without-hyphens>/mount, mount_id integer,
device major:minor, source kernel mountinfo source, integrity DM_VERITY,
readonly/noexec/nosuid/nodev true. Bind only gamedata and embedded from that
root into the existing native game namespace; keep saves and engine separate.
Cloud independently validates exact namespace binds and game invocation.
120 s renewable active lease via status. Do not mount arbitrary received
paths; retain existing trusted IPC/session and execution checks. The user
interface should show preparation progress, with cancel and stable errors;
after PREPARED start promptly and do not wait for full download. Background
state may be displayed but should not block gameplay.

## Explicit operator-only configuration (not an activation command)
Private 0700 root-owned profile subdirectories native-squashfs-pilot-v1 and
native-squashfs-vfs. First holds descriptor.json (signed exact published
descriptor) and hash.verity (authenticated by descriptor). Existing volatile
quiesce directory marker native-squashfs-pilot-v1 is a private JSON state
with exact keys boot, generation, manifest_digest, descriptor_sha256.
Must match current boot, authenticated signed selection and signed descriptor.
Slot3 existing rclone must be running with --cache-dir pointing to the
dedicated profile subdirectory, --vfs-cache-mode full,
--vfs-cache-max-size 6G, --vfs-cache-min-free-space 4G, and signed
--vfs-read-chunk-size NM, --vfs-read-chunk-streams N,
--vfs-read-ahead NM. Existing slot profile is not rewritten automatically.
Activation and exact device tools are pending physical qualification.
No need to sign or publish a new catalogue for Ubuntu validation.

## Validation
Development focused regression: 135 executed, 18 skipped, no failure,
including 9 new tests of framed IPC, progress, cancellation, recovery,
media gates and VFS configuration. Synthetic process and mount fixtures
do not qualify NG. Ubuntu validation is one command from repository root:
```bash
bash tools/validate-squashfs-r01-k6.sh
```
It runs the consolidated tests, then authenticated warm preload through
the shared kernel volume in a separate RO rclone lab, asserts cleanup
and permanent service health, uses sudo du for the root-owned lease
directory, and leaves cache ranges intact. It does NOT run the real NG
backend against TVH or launch a game. No production service/credential
changes and no addon publication. MASTER NG/NE physical and production HOLD.

## R01-L/M follow-up
See SQUASHFS_R01_L_M.md for the bounded cache-cleaner admission window,
additional required rclone flags and MQPACK runtime retirement. Wire
contract is unchanged.
