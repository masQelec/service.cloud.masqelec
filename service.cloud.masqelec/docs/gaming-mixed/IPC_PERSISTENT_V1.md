# Persistent Gaming IPC — development implementation

Coordination: issue #8, proposal 7926802099, ACK 7927143966.
Base: Cloud 2.3.42 (05a32370197adf31840086e77e0e849864b6ad1b).
Target: 2.3.43. This commit is opt-in development code, not a release.

The existing Cloud daemon may be started with --gaming-ipc on canonical
KodiELEC runtime/profile paths. It opens gaming-ipc-v1.sock in its existing
/run/masqelec-cloud-quiesce directory, in addition to the health socket.
No additional service or Python process per request. Socket mode 0600,
directory 0700, root UID checked on every accepted connection. The legacy
CLI remains available. Do not select or enable the daemon on a live device
until storage ownership, systemd installation and physical tests are complete.

## Framing
AF_UNIX SOCK_STREAM; uint32 big-endian byte length followed by UTF-8 JSON.
Maximum request 16384 bytes, native request maximum 8192; control response
65536 and bulk response 33554432 bytes. Only four concurrent connections;
a separate admission lane for heavy requests, existing controller locks remain
authoritative. Idle connections expire after 60 seconds; started request
frames have a two-second total receive deadline. A client may reconnect and
renegotiate for read-only/status requests. Writes have a 30-second budget.

Request envelope: {"transport":"cloud-gaming-ipc/1","id":"1","protocol":"transport/1","request":{"operation":"capabilities"}}
Response: {"transport":"cloud-gaming-ipc/1","id":"1","response":{...}}
Transport error: {"transport":"cloud-gaming-ipc/1","id":"1","error":{"code":"..."}}

Negotiate before using gaming/1, gaming-mixed/1 or gaming-navigation/1.
Capabilities list implemented protocols, operations, limits and features.
Native protocol responses remain unchanged. The Navigation JSON adapter
accepts view, image (sha256), editorial-capabilities and resolve
(session, boot, system, game, generation).
C13 remains on its existing signed editorial inbox/ACK mechanism.

Errors NEGOTIATION_REQUIRED, PROTOCOL_UNAVAILABLE and BUSY_NOT_DISPATCHED
mean no controller operation dispatched. DISPATCH_UNCERTAIN and RESPONSE_LIMIT
must not trigger automatic mutation replay; reconcile existing boot/session/
reservation. A disconnect is not a cancellation. A malformed complete envelope
closes the connection; invalid frame lengths or incomplete frames can close
without a reply. ID is correlation only, not a deduplication token.

## Cache
Native handlers share a bounded single authenticated navigation snapshot.
Existing Store.read validation is reused on first access, then file identity
checks of view, revision floor and the authority key invalidate on replacement.
Unsigned views are not cached. If files change during verification, retry once
or reject; do not retain stale authenticated data after failure. CLI and
publication paths retain uncached verification. Existing admission, selected
resource and mount checks remain in place. No grouped launch capability yet.

Health snapshot optionally adds gaming_ipc_metrics with bounded per-operation
dispatch p50/p95/count and cache hit/miss/load totals, without paths, keys or
request bodies. Physical latency, queue timing, full systemd lifecycle and
FUSE selected-resource timing still need measurement.

## Validation
Development executor: 12 transport tests, 6 snapshot-cache tests, 4 adapter
tests (CLI response parity with controlled inputs), 12 existing navigation
tests, 14 existing scheduler tests passed. Existing daemon suite: 7 pass,
5 failures, same failing cases reproduced on the unchanged Cloud 2.3.42 daemon
in this executor (AF_UNIX filesystem socket bind EPERM / socket unavailable). No claim of physical socket or NG/NE validation. Systemd remains
opt-in; no version bump, installation, release or change to branch 21.

## 2.3.43 supervisor agreement — role, exact capability, independent lanes

The updated EmuELEC design uses its existing privileged Python supervisor as
the persistent Unix client. No extra interpreter/process is necessary per
request; no C++ client or extra backend is required. GamingCloud 2.3.42
fallback is not required by EmuELEC. Cloud retains its existing CLI for
diagnostics and LOCAL/USB admission before a session only.

Example exact transport capability response after packaging 2.3.43
(current development code reports 2.3.42 from addon.xml):

```json
{"transport":"cloud-gaming-ipc/1","id":"1","response":{"result":"OK","cloud_version":"2.3.43","protocols":{"transport/1":["capabilities","role"],"gaming/1":["capabilities","status","prepare_gaming","confirm_gaming","cancel","release","reconcile"],"gaming-mixed/1":["capabilities","open","view","image","prepare","status","handoff","attach","cancel","release","reconcile"],"gaming-navigation/1":["editorial-capabilities","view","image","resolve"]},"limits":{"request_bytes":16384,"legacy_request_bytes":8192,"control_response_bytes":65536,"bulk_response_bytes":33554432,"idle_seconds":60,"max_connections":4,"frame_seconds":2,"write_seconds":30,"control_workers":1,"bulk_workers":1},"features":["independent-bulk-control","authenticated-navigation-cache","prepare-resolves-direct"]}}
```

Role request after negotiating on that connection:
```json
{"transport":"cloud-gaming-ipc/1","id":"2","protocol":"transport/1","request":{"operation":"role"}}
```
Success: {"transport":"cloud-gaming-ipc/1","id":"2","response":{"result":"OK","role":"MASTER"}}
CLIENT is the other successful value. Unverified identity:
{"transport":"cloud-gaming-ipc/1","id":"2","response":{"result":"BLOCKED","role":"UNKNOWN","reason":"ROLE_UNVERIFIED"}}
Uses existing standalone role detection via gaming_editorial.role(), never
imports Kodi and does not infer a role from the absence of identity.

Keep separate persistent connections to the same endpoint, each negotiating
capabilities: control and bulk (open/view/image). Independent semaphores
bound one long control and one bulk dispatch; light status/cancel/capability
requests do not wait for them. The authenticated snapshot lock is shared
for initial validation/invalidation only; image bytes/transfer do not hold
it. A cold generation can still require validation before either operation.
No additional service. Connection idle expiry after 60s is normal; reconnect
and negotiate when safe, without replay of unanswered mutations.

Native protocol errors are returned unchanged in response. Envelope errors:
* NEGOTIATION_REQUIRED, PROTOCOL_UNAVAILABLE, BUSY_NOT_DISPATCHED: controller
  has not been called.
* DISPATCH_UNCERTAIN, RESPONSE_LIMIT: operation may have completed; no replay.
* INVALID_FRAME (id null): malformed complete envelope; server closes.
  Invalid lengths/incomplete frames, unauthorized peer, timeout or lost
  connection can close without response.
Error envelope: {"transport":"cloud-gaming-ipc/1","id":"1","error":{"code":"BUSY_NOT_DISPATCHED"}}.
A transport id is not a reservation or idempotency key.

Recovery: keep original boot/session/reservation in supervisor journal. Reconnect,
negotiate and query gaming/1 status for session and gaming-mixed/1 status
for reservation. PREPARING/CANCELLING: poll or explicit cancel by reservation;
PREPARED: continue to handoff only after status/identity verified; OFFERED
without received source: do not infer path or replay handoff; restore Kodi and
reconcile if no game process exists. RUNNING: retain reservation, check game
instance and use release after actual exit; reconcile after safe Kodi restore
if necessary. RELEASED/CANCELLED terminal: retire journal; EXPIRED/IO_FAILED:
recover/cancel/reconcile as native controller allows. UNKNOWN/BOOT_MISMATCH
is not evidence of success; stop launch and reconcile before new reservation.
Original admission and game-exit proof remains authoritative.

For a signed navigation selection (gc-id), Direct.prepare under the existing
mixed-work/admission locks verifies the pinned generation, library, platform,
eligible format, resolver, relative path, gc-id, selected stat/revision and
mount receipt. PREPARE now looks up the row and resolver with one document
read. With prepare-resolves-direct and mixed capability REMOTE_READ, the
supervisor may omit the prior read-only Navigation resolve request. It must
already have the selected generation/library/system/game and pin via open;
handoff still verifies the actual mounted resource and game state, attach
after actual launch, release after exit. No grouping/atomicity or support for
complex formats is promised.

LOCAL/USB: Internet outage is not IPC outage. Use normal gaming/1 admission
via socket if available, independently of cloud mounts. If Cloud is installed
but IPC unavailable before starting a new session, existing gaming/1 CLI
may be used solely for emergency LOCAL/USB admission using the same controller
and proof, not for launching CLOUD or replaying an uncertain mutation.
No alternate transport during active/uncertain reservation. If the admission
controller itself is unavailable or rejects the session, keep Kodi available
and offer recovery instead of bypassing proof. This exceptional CLI path is
not GamingCloud compatibility with 2.3.42; normal 2.3.43 path uses socket only.

The existing native scheduler also receives the catalogue workers, reusing
gaming_editorial.role() and existing gaming_mixed.refresh/gaming_navigation.tick.
When enabled via --gaming-ipc, periodic catalog work runs in NORMAL with route
available, on 300-second cadence and after network/Gaming return. No separate
scraper, role implementation or daemon. Installation and autonomous storage
recovery are separate remaining work; no version bump at this commit.

## Persistent unit registration (development)

The existing Cloud addon registers the independent
`masqelec-cloud-backend.service` in CoreELEC's persistent system.d directory.
The installer uses the existing exclusive durable artifact writer, checks the
loaded fragment and refuses operator units, symlinks and unknown drop-ins.
Registration may reload the systemd manager, but never starts/stops/enables
services or changes the owner selector. No change to rclone unit files,
mount topology, Kodi or Tvheadend. The unit is not bound to Kodi's lifetime.
It exits normally when the persistent owner is still addon.

This is the registration step, NOT activation or a release. The selector
remains addon on existing installations. Before autonomous activation,
the remaining storage/OAuth/recovery ownership audit and real-device
systemd/mount tests are required. No forced restart or automatic promotion
is permitted by this commit.

## Autonomous Slot 3 maintenance (development)

The existing Slot 3 worker is shared by the addon and backend via
`backend_slot3.SlotMaintenance` and the existing owner selector. Kodi
dispatches the worker only with owner=addon; the selected daemon runs it
on a dedicated single-thread pool, independent of the catalog and IPC.
The same scheduler key and common writer/admission fence are retained.
The existing NG runtime eligibility, mount receipt, OAuth reader grant,
native writer and role checks remain authoritative.

ZeroTier identity parsing and the bounded OAuth probe no longer need to
import Kodi for this path. The probe uses the verified shared NG runtime
entry; multimedia token maintenance continues to use its existing binary
resolver and shared probe. During GAMING/closed admission or offline,
no new slot repair/publication job is started. Existing native mounts
and their OAuth/VFS remain running; a broken mount is not remounted under
an active game reservation. Shutdown closes only the credential publisher,
not the mount. The worker does not change multimedia or Tvheadend units.

Autonomous multimedia startup and account-scoped OAuth still need porting
and physical verification. The systemd unit is registered but not enabled
by this development commit. No contract or version change.

## Committed multimedia runtime recovery (development)

The existing active NG recovery path is shared through
`rclone_runtime_update.maintain_committed_media`. The native daemon uses it
on the existing maintenance worker lane, with the same rclone_runtime
scheduler key and writer fence as Kodi. No additional daemon, mount process
or recovery implementation. Native eligibility requires enabled feature,
committed NG binary, ACTIVE layout and an open NORMAL admission gate.

The headless path requires positive process absence, inactive Kodi and the
two gaming systemd units with no jobs or cgroup members, and no tracked Kodi
jobs. Before any mutation it independently checks Tvheadend's existing
activity API (including legacy fallback), rechecks absence and admission.
Unknown activity, recording or impending recording defers repair. Healthy
mounts are untouched. Only fully absent multimedia topology or the existing
verified deleted-bind repair is eligible; foreign/ambiguous partial mounts,
active native writers and pending journals stay blocked. No binary staging,
runtime migration, rollback, OAuth replacement or legacy cutover is started
by the daemon. During GAMING existing native rclone OAuth/VFS and mounts stay
alive; disruptive repair is deferred.

Kodi retains its existing recovery path while active and its other
Kodi-dependent maintenance. Same scheduler task and cross-process writer
fence prevent duplicate simultaneous recovery. NE remains on its existing
maintenance path; standalone multimedia OAuth and activation remain pending.

## Autonomous account-scoped multimedia OAuth (development)

The existing MQC2 v2 MASTER publication and CLIENT account transaction
engines receive an independent headless caller. The daemon requires the
existing committed NG runtime, verified device role, NORMAL admission,
network route and positive Kodi/game absence with Tvheadend idle. The
Kodi service records the already validated Cloud branch in its durable
scheduler for the current boot and addon version; the daemon does not
guess a release branch, use legacy MQC2, or disclose credentials.

The same account-v2 OAuth schedule key, common writer fence and role and
release gates are used by Kodi and the daemon. The bounded shared rclone
probe uses the committed runtime binary, never another native mount.
MASTER continues authenticated CAS/readback; CLIENT continues the
existing private-copy AUTH probe and exact-account durable transaction,
with a fresh absence/Tvheadend/role check through the existing playback
callback before recovery. No recovery on rate limit or ambiguous
connectivity. No new publication or OAuth replacement during GAMING;
native rclone keeps its normal token refresh and VFS. Network requests
recheck normal admission and role and disallow redirects, wrong refs and
the legacy endpoint. Unfinished existing journals retain their current
blocking/recovery rules. No activation or release-version bump here.

## 2.3.43 candidate: managed activation on NG

On Kodi addon startup, only a qualified NG device with an existing committed
rclone runtime, ACTIVE rollout and verified MASTER/CLIENT role is eligible.
Before acquiring the normal Kodi ownership lease, activation fences admission,
checks for ongoing Cloud/Kodi/gaming work, verifies the exact managed systemd
unit and selects the daemon under the exclusive backend lease. It starts the
unit asynchronously and verifies both local sockets, the root peer PID against
systemd MainPID, NORMAL status and the complete 2.3.43 transport capabilities.
Only a verified backend is enabled for subsequent boot.

The activation lock defers new maintenance dispatch during this handoff. No
rclone mount, Kodi or Tvheadend unit is stopped. If this invocation's new
backend fails readiness or enabling, it cancels its own unit start and
restores ADDON only after systemd confirms no PID/job and the backend lease
is free. Otherwise it retains DAEMON ownership and reports blocked rollback
rather than allowing two writers. An already active but unverified backend
is not automatically terminated; investigate it before any update/restart.
An existing healthy enabled backend is reused without restarting it. A
previously enabled but inactive unit may remain enabled after fallback;
--start-if-selected exits without workers when ADDON owns the selector.

Unsupported or uncommitted devices remain on the existing path. If initial
NG runtime commitment completes during Kodi operation, activation is deferred
until a subsequent Kodi addon startup. The physical NG boot, Kodi/EmuELEC
round trip, mount PID retention and latency measurements are release gates;
NE has not been homologated for this activation. IPC schemas are unchanged.


### NG cold-boot slot 3 recovery

The 2026-12-22 MASTER NG reboot confirmed the daemon and IPC booted normally,
but slot 3 remained absent while the last successful gaming_slot3 schedule
record from the previous boot was younger than the 300-second interval.
The shared slot worker now scopes successful maintenance intervals to the
current boot: the first NORMAL, network-eligible cycle can recover slot 3
without waiting for a previous boot's success to expire. Subsequent cycles
retain the 300-second interval, same-boot daemon restart suppression and
existing pending retry backoff. No new mount process, systemd unit or IPC
change; existing role, writer, mount topology and admission checks remain.

## 2.3.43 RC3: physical-session performance follow-up

EmuELEC 1.0.13 commit 85d96f564ce69b3b28e81179635f36d40a1f3646 reported
VIEW 88 ms, OPEN 184 ms, PREPARE 5708 ms, HANDOFF 133 ms, ATTACH 114 ms,
RELEASE 117 ms and 12.9 s to audio. No independent RESOLVE or repeated ROLE
was observed. These numbers are physical RC2 observations, not RC3 benchmarks.

PREPARE now measures admission, catalogue (including cache access), route,
receipts_before, fuse_identity, receipts_after and commit in the existing
bounded internal operation metrics (prepare-stage:*). No request or response
field changes to Gaming transport/domain protocols. The native private backend
status reports these numbers; they do not contain paths, IDs or credentials.
Direct preparation keeps the authenticated selection, revision, read-only
mount receipts, per-component mount-ID/device checks, cancellation and durable
admission/commit. Each receipt boundary uses one mountinfo sample for both
mounts; a redundant receipt pair inside fd traversal is eliminated. A local
route check replaces the full storage observation inside Direct. HANDOFF
retains a fresh before/after receipt check. No payload read or full ROM copy.

Kodi skips the storage writer when prepare_cloud_storage has already positively
verified the live layout and staging is disabled. Three release-disabled
workers are not launched in this configuration; cutover and runtime checks
share a sequential periodic Kodi worker, retaining both writer fences and
initial cutover. Kodi-dependent OAuth, PVR, library and safety checks remain.
The daemon uses the same bounded private log file/lock/record format as Kodi;
Kodi attachment does not rotate away the running daemon's records. The
journal remains a secondary backend record. Continuous report data is
re-sanitized; per-frontend startup severity counts are explicitly labelled.
Advisory process CPU/RSS/PSS sampling is in NORMAL at most every 300 s, never
a prerequisite for launching. Early clock verification is observational,
not an attempt to set system time. A known deferred writer-busy early event
is informational, not a recovery failure; unknown warnings are unchanged.

### Platform expansion boundary

Navigation identifies platforms dynamically from roms/<platform>/<file>; no
engine/platform allowlist is imposed by the inventory. Examples: Nintendo
(NES/FDS, SNES, GB/GBC/GBA, N64, DS/3DS), Sega (SG-1000, SMS, GG, MD/32X,
Mega-CD, Saturn, Dreamcast), Atari (2600/5200/7800, Lynx, Jaguar, 8-bit/ST),
NEC (PCE/SGX/CD), SNK (NGP/NGPC, Neo Geo), Bandai (WonderSwan), arcade
(MAME/FBA/FBNeo), MSX, Amiga, C64, Spectrum, CPC, PC/PC98, and ports are
inventory domains, not certified NG/NE execution support. All are subject
to file classification, signed generation and applicable admission checks.

Additional recognizable disk/descriptor formats m3u8, toc, mds, hfe, woz,
nib, 2mg, mx1 and mx2 are navigation-only pending a negotiated content policy.
Direct admission explicitly declines known arcade archive/CHD sets (arcade,
mame, mame2000/2003/2010, fbneo, fba, neogeo) without an authenticated
dependency closure, rather than implying a clone/parent/BIOS set is complete.
Existing unavailable descriptor/port policies remain. BIOS and saves are not
menu entries. Existing single-resource direct formats retain their behavior;
REMOTE_READ certifies the resource identity, never emulator compatibility.
Compound launches need a signed primary/dependency closure and a responsible
NG/NE engine policy from EmuELEC. No change to stable gc-id, signature,
incremental publication, local saves, RO targets or PortMaster scope.
NE backend/mount qualification itself remains pending and is not enabled here.

RC3 requires a fresh physical boot and integrated test; do not infer a latency
improvement from reduced calls alone. RC2 remains the previously verified
physical rollback candidate.

## 2.3.43 RC4: Slot 3 FUSE metadata latency

The physical RC3 sample measured PREPARE 6268.626 ms, including
fuse_identity 6240.579 ms (99.55%); all other work was 28.047 ms.
Do not reduce authentication, mount checks or receipt fences for this cost.

Direct preparation and handoff now traverse directories with Linux
O_PATH|O_DIRECTORY|O_NOFOLLOW, without opening directories for reading.
Each launch still opens fresh descriptors, verifies each mount ID and
device, checks the regular nonempty leaf and signed resource revision, and
rechecks receipts before/after. No persistent fd cache or ROM payload
prefetch is introduced. PREPARE reports nested fuse_root, fuse_dirs,
fuse_leaf_lookup and fuse_leaf_stat timings; these are contained in
fuse_identity and MUST NOT be added to it. Names contain no paths.

Only the Slot 3 mount uses dir-cache-time 5m and explicit poll-interval 1m
(the polling interval is shorter than the directory cache lifetime).
These cache metadata, not complete ROM contents. Cloud-side changes may
be seen on the polling interval if change notification is supported;
otherwise cached directory entries may remain stale until expiration
(up to five minutes). The signed generation and fresh fd/receipt checks
are unchanged; this is not a new guarantee of instant remote consistency.
Multimedia rclone arguments, OAuth, admission, IPC and systemd units are
unchanged. The new arguments are applied on the next normal Slot 3 mount
start; never restart an active mount just to change cache options.

RC3 remains the physically verified baseline. Compare cold/warm launch
latencies on MASTER NG, including a different title and an idle interval;
RC4 speed and NG FUSE behavior are not certified by local tests.

## RC5: contenido directo con dependencias

La extensión negociada y el contrato privado se documentan en [DIRECT_CONTENT_V1.md](DIRECT_CONTENT_V1.md).
