# R30-B — gaming-download/1 (candidate, disabled in production)

Reference: Cloud 2.3.43 RC18, commit `55db8f3fcb6ee5cc69e34d478a5583a401c2d0ca`.
This is a provider-core candidate for the Cloud/EmuELEC contract. It does not
activate download traffic, publish manifests or change the GamingCloud mount.
Do not use it as an authorization to deploy clients.

## Responsibility and security

Cloud prepares and authenticates a complete, explicitly authorized content
closure; it supplies verified source blocks and persistent transfer identity.
EmuELEC selects and owns the USB, reserves space, verifies all hashes,
persists destination checkpoints, handles filesystem compatibility and
publishes the installed game atomically. Cloud accepts no destination or
arbitrary source path and never writes to the USB. Installed content needs no
further Cloud authorization. Offline execution still depends on EmuELEC's
compatible engine/BIOS and the complete validated installation.

The existing authenticated navigation snapshot and signed direct-content/1
policy are the authority for game identity, primary revision, and dependencies.
A missing or mismatched declared policy is not permission to guess a closure.
Standalone cartridge formats without required policy are admitted only for
the explicit standalone allowlist. Arcade parent/BIOS/CHD and signed optical
descriptor/track closures are supported by the manifest producer; CUE/GDI
references must match the signed list. Multi-disc playlists and native ports
remain unavailable until a complete authenticated policy exists. Nothing
downloads, copies or scans the entire catalogue automatically.

## Signed manifest, canonical bytes and paging

Example body shape (illustrative values, not an actual manifest):

```json
{
  "schema": "gaming-download/1",
  "library": "11111111-2222-4333-8444-555555555555",
  "game_id": "gc-<32 lowercase hexadecimal>",
  "resource_revision": "<primary revision SHA256>",
  "system": "gba",
  "romset": null,
  "entrypoint": "roms/gba/Fixture.gba",
  "total_bytes": 17,
  "resources": [
    {
      "id": "r-<first 32 hexadecimal characters of SHA256 of UTF-8 path>",
      "path": "roms/gba/Fixture.gba",
      "kind": "primary",
      "bytes": 17,
      "revision": "<revision SHA256>",
      "sha256": "<full file SHA256>",
      "range_integrity": {
        "chunk_bytes": 1048576,
        "digests": ["<SHA256 of bytes 0 through 16>"]
      }
    }
  ]
}
```

Actual body requires exact fields and at most 32 resources, positive byte
sizes, unique safe relative paths within roms/bios, no hidden/redacted
components or case/normalization/path-prefix collisions, exactly one primary
first, declared total equal to the sum, SHA256 for every file and every
1 MiB block (last block may be smaller). Kinds: primary, parent, arcade_bios,
chd, track, bios. Do not invent a mapping to a native-ports or multidisc
manifest. `resource_revision` is the primary revision; the manifest digest
binds *all* dependency revisions and checksums, so an unchanged primary
cannot silently substitute dependencies.

Envelope: `{"body": BODY, "signature": BASE64_ED25519_SIGNATURE}`.
Canonical JSON is UTF-8, sorted keys, separators comma and colon without
spaces, ensure_ascii=false, no NaN/infinity, **one final LF** (existing
`gaming_catalog.encode`). Sign the byte sequence
`b"masqelec-gaming-download-manifest-v1\0" + ascii_lower_hex(SHA256(canonical_body))`
where the domain ends in a literal NUL. The existing pinned navigation
Ed25519 public key is the only trusted key. No key is supplied by the
manifest. The manifest digest is SHA256 of canonical **whole envelope**.
Verify the assembled digest, canonical encoding, signature, all schema
constraints, identity and expected revision independently in EmuELEC.
A signed manifest proves the prepared set, not current network availability;
each read checks the authenticated current closure again and verifies bytes.

## IPC (existing root-authorized cloud-gaming-ipc/1 frame)

Existing transport negotiation must be performed on each connection. Check
`protocols["gaming-download/1"]` explicitly. RC18 and default R30-B runtime
do not announce it. An injected test controller announces it and reports
`production=false`; a real consumer must not interpret that as production
availability. No new socket. Transport request envelope is unchanged:
`{"transport":"cloud-gaming-ipc/1","id":"unique-frame-id","protocol":"gaming-download/1","request":{...}}`.
All request field sets below are exact (including operation). All responses
contain `version:"gaming-download/1"` and `result:"OK"|"BLOCKED"`.
Transport errors are not domain success.

| Operation | Fields in request in addition to operation |
| --- | --- |
| capabilities | none |
| manifest | game_id, resource_revision, offset, manifest_digest |
| start | request_id (32 lowercase hex), game_id, resource_revision, manifest_digest |
| read | transfer_id, epoch, resource_id, offset, count |
| status | transfer_id |
| pause | transfer_id |
| resume | transfer_id, epoch (last observed PAUSED epoch) |
| cancel | transfer_id |
| reconcile | transfer_id |
| complete | transfer_id, manifest_digest, verified (true) |

- capabilities: operations, block_bytes=1048576, manifest_page_bytes=32768,
  manifest_max_bytes=8388608, max_resources=32, active_transfers=1,
  concurrent_reads=1, destination_owner=EMUELEC, progress_owner=EMUELEC,
  production=false.
- manifest: first request offset=0, manifest_digest=null; all later pages
  require the first response's digest. Offsets aligned to 32768. Response:
  manifest_digest, total_bytes (envelope length), offset, bytes, sha256
  (page hash), data (standard base64 raw canonical envelope page).
  Bound total response below 64 KiB. No paging by arbitrary filename.
- start: client creates and **durably records** request_id before issuing it.
  Repeating same request_id and binding returns the same opaque transfer_id
  (32 lower hex), including terminal state after reboot. Different binding
  gives REQUEST_CONFLICT. One nonterminal transfer per device. No second
  transfer may bypass uncertain cancellation/recovery.
- read: exactly one aligned 1 MiB block, or the exact final partial block.
  Response: transfer_id, epoch, resource_id, offset, bytes, sha256, data
  (standard base64). Verify every field, decode length, expected block SHA256
  against manifest before durable write. Requests for the same block can be
  retried; never append blindly. Only offset and resource IDs are accepted.
  Response uses existing bulk limit (max ~1.4 MiB encoded per block).
- state response (start/status/pause/resume/cancel/reconcile/complete):
  transfer_id, game_id, resource_revision, manifest_digest, state, epoch,
  total_bytes (content size), verified_source_bytes, reason (string or null),
  source_quiescent (boolean). verified_source_bytes counts unique verified
  source blocks, **not received, persisted or installed bytes**. The USB
  client's durable checkpoint is the only authority for transfer progress
  and re-reading on resume. A successful response may have been lost;
  repeating an already verified range does not increment the counter.
- complete: accepted only for matching digest, verified=true, every source
  block verified and no in-flight I/O, with current closure matching.
  Cloud trusts the independent verified installation receipt asserted by
  EmuELEC; it cannot inspect USB writes. Repeated complete after terminal
  success returns COMPLETED. Destination completion is consumer responsibility.

## States and recovery

RUNNING allows reads only with current epoch and NORMAL admission.
PAUSING/CANCELLING/RECOVERING are uncertain and forbid new reads. PAUSED is
only emitted after the source driver positively attests quiescence and there
is no in-flight source read or delivery frame. Poll status or reconcile at
reasonable intervals (proposed 1 second); never force-release or delete the
journal. CANCELLING settles to CANCELLED only with the same idle proof.
A transfer may be BLOCKED by integrity/manifest/source failure; explicitly
pause/reconcile and then resume from a verified checkpoint if still valid,
or cancel. If the manifest changed, cancel rather than mixing revisions.

A daemon/device restart fences the previous epoch and places active
transfers in RECOVERING (CANCELLING remains cancelling); no auto-resume.
Reconcile checks source idle; resume requires current PAUSED epoch,
unchanged manifest, NORMAL and idle proof. A replay of the most recent
successful resume is idempotent; an old resume cannot undo a later pause.
Cancel is a safe stop and is repeatable. Only terminal records permit a new
request. The private FULL-sync SQLite transaction journal retains terminal
request identities for repeatability; block accounting rows are erased on
terminal state. No silent journal truncation or arbitrary cleanup.

Before gaming, EmuELEC must stop requesting blocks, discard any in-flight
or stale-epoch response, flush/close its own destination writer and verify
PAUSED **and** source_quiescent=true (or safe terminal state). A complete
local IPC frame may still be buffered at the peer after sendall; Cloud's
attestation does not cover EmuELEC's pending application writes. Do not
launch on an incomplete response. The injected dispatcher fences
prepare_gaming against resume/start/read using the same controller lock;
actual production/legacy paths still need physical admission validation.

## Errors

BLOCKED reason codes include INVALID_REQUEST, INVALID_OFFSET, INVALID_RANGE,
GAME_UNKNOWN, RESOURCE_UNKNOWN, TRANSFER_UNKNOWN, REQUEST_CONFLICT,
TRANSFER_ACTIVE, TRANSFER_NOT_RUNNING, TRANSFER_TERMINAL, STALE_EPOCH,
RECONCILE_REQUIRED, TRANSFER_INTERRUPTED, TRANSFER_INCOMPLETE,
VERIFICATION_REQUIRED, GAMING_ACTIVE, BUSY, SOURCE_UNVERIFIED,
SOURCE_UNAVAILABLE, CONTENT_CHANGED, INTEGRITY_FAILED, MANIFEST_UNAVAILABLE,
MANIFEST_UNVERIFIED, MANIFEST_INVALID, MANIFEST_LIMIT,
DEPENDENCIES_UNVERIFIED, REVISION_UNVERIFIED, NAVIGATION_UNAVAILABLE,
MOUNT_CHANGED and STATE_UNCERTAIN. Transport errors include
BUSY_NOT_DISPATCHED, PROTOCOL_UNAVAILABLE, DISPATCH_UNCERTAIN and
negotiation/framing errors. On uncertainty retain the consumer journal,
query/reconcile the same identity and retry boundedly. No blind new start.

## Producer

`python3 -B -m lib.gaming_download_producer --game gc-... --prepare` is an
explicit administrative preparation command, not an automatic job. It is
restricted to MASTER, existing authenticated navigation, signed direct
policy, quiesce admission, mount identity and the private existing signing
key. It hashes only the selected source set with fenced mount descriptors,
checking revision and observed identity before and after the read and
checking the current closure again before signing/saving. It can reuse
an exact existing signed manifest. It writes one private manifest at
`PROFILE/gaming-download-v1/manifests/<game_id>.json`. No remote publication
or automatic client distribution is implemented; no key copied to clients.
The command must not be used on real data until the controlled MASTER phase
is authorized.

## R30-B gates and limitations

- Tests use deterministic synthetic files and ephemeral Ed25519 keys,
  including actual framed socketpair transfer, pause during an outstanding
  read/frame, reboot/cancel recovery, and duplicate start/read/resume.
- Existing runtime `serve()` never injects this controller; it cannot
  start a download. No new service, permanent worker or mount.
- A real bounded transport with positive cancellation/idle proof is **not**
  implemented. Existing FUSE/rclone may retain read-ahead beyond closing a
  file. Do not substitute `idle=lambda: True` in production.
- Real transfer driver, source availability admission, authenticated
  manifest distribution/pin lifecycle, explicit bandwidth/low priority
  control and legacy/IPC admission under physical NG/NE remain R30-C or
  subsequent gates. No claim of RAM, bandwidth or physical timing
  performance. One block is bounded, plus encoded copy and cached signed
  manifest; measured memory ceiling remains pending.
- No changes to arcade-cache/1, direct-content/1, historical-recovery/1,
  C13, Kodi/Tvheadend, mount options, USB filesystem, or addon.xml version.
- Never deploy to CLIENTES until bilateral homologation and authorization.

## R30-C — experimental private transport and delivery

The default provider remains absent from transport capabilities. R30-C adds
an opt-in **MASTER NG pilot only**, not a production feature. No authorization
marker is installed by packaging. The pilot requires the exact private file
`gaming-download-v1/pilot-enable` containing `R30-C-MASTER\n`, mode 0600,
under the existing addon profile (directory 0700, root-owned). Read only at
backend startup. Do not enable until the consumer and the physical test plan
are agreed, no transfers or gaming sessions are active and normality is
verified. Removal and subsequent controlled reload disable the pilot;
do not remove a marker as a substitute for reconciliation. The advertised
download capability still declares `production: false`.

Transport uses the existing attested NG rclone runtime and existing isolated
Slot3 configuration. It does NOT read payload through FUSE during transfer.
A child runs `rclone cat` for one bounded range, with a 2 MiB/s rclone
bandwidth setting, a 4 MiB maximum verified in-memory resource window,
one active transfer and one concurrent read. Network timeouts and a
45-second child deadline bound ordinary failures; individual IPC blocks
remain 1 MiB. Actual wire throughput, memory use, token lifetime and
interference with multimedia must still be measured on MASTER. A
short-lived environment contains only the existing GamingCloud credentials
without a refresh token; no new credential file is written. An expired or
near-expiry token defers transfer; normal Slot3 maintenance remains the sole
credential owner. No rclone configuration or mount is modified. Runtime
qualification for NE is pending and NE does not advertise this pilot.

Every prefetched block is checked against the signed range digest before
any bytes are returned. The process must exit and be reaped before data
delivery. The child inherits both the ledger ownership and existing quiesce
lease; on cancel/pause the owned process group is killed and reaped. The
controller still waits for the current IPC frame to finish or fail before
confirming `PAUSED` / `source_quiescent: true`. An interrupted read may return
an error; the client must consult status and discard unpublished blocks.
A stuck child or uncertain state does not establish a successful pause.
The volatile window is discarded on stop. No local source payload cache.

Manifest delivery uses a fixed private remote location:
`users_gaming_1:bios/.masqelec-download-v1/<game_id>.json`.
An administrator can import a signed manifest from this location before
activating the pilot with
`python3 -B -m lib.gaming_download_runtime --receive gc-...`
from the addon directory. Only a fixed game identifier is accepted, with
size limit, pinned navigation signature, exact live revision and dependencies,
then atomic storage in the existing manifests directory. A signed local
manifest already prepared by the MASTER producer requires no receive.
No upload, bulk manifest generation, production distribution or client
activation is performed by R30-C. A publisher for the private remote and
automatic discovery/delivery to clients are still pending.

Physical acceptance must cover real rclone crypt range support, exact byte
integrity, token expiry, interruption, restart, pause (including in-flight
frame and no orphan child), resume, and simultaneous Kodi/Tvheadend
playback. Confirm protected processes and mount identities unchanged.

## R30-C-FIX1 — navigation-admission/1

Optional extension of gaming-download/1. Advertised in its capabilities
response as `extensions: ["navigation-admission/1"]` and the four operations
below in both operation inventories when the MASTER pilot is enabled.
The existing framing, transfer requests, signatures, resource hashes,
epochs, pause/resume, completion and destination ownership are unchanged.
No changes to GAMING mode or other quiesce workers.

### Requests (exact fields)

All are normal gaming-download/1 IPC requests, inside the existing
cloud-gaming-ipc/1 frame. `boot` and `session` are the canonical UUIDs
of the current authenticated gaming/1 session. `token` is the opaque
lowercase 32-hex ticket returned by the provider. No path or credentials
are supplied by the consumer.

```json
{"operation":"navigation-enter","boot":"<boot UUID>","session":"<session UUID>","frontend_ready":true}
{"operation":"navigation-status","boot":"<boot UUID>","session":"<session UUID>"}
{"operation":"launch-pause","boot":"<boot UUID>","session":"<session UUID>","token":"<token>","writer_quiescent":false}
{"operation":"navigation-return","boot":"<boot UUID>","session":"<session UUID>","token":"<token>","frontend_ready":true}
```

All success replies:
```json
{"version":"gaming-download/1","result":"OK","extension":"navigation-admission/1","boot":"<boot UUID>","session":"<session UUID>","token":"<token>","phase":"BROWSING","source_quiescent":true,"transfer_id":null,"transfer_epoch":null,"transfer_state":null,"navigation_authorized":true}
```

Phases are BROWSING, PAUSING, LAUNCH_READY. Transfer fields are null if
there is no nonterminal transfer; otherwise they identify the active
transfer and its existing epoch/state. source_quiescent is an observation,
not launch permission. The only launch permission is the matching
LAUNCH_READY reply to launch-pause (or an exact navigation-status recovery
of that phase and token). navigation_authorized is true only for the
current daemon's explicitly armed browse ticket.

### Consumer ordering (all LOCAL, USB, GamingCloud, native-port launches)

1. Confirm gaming/1 GAMING, open/restore the frontend, ensure no game
   is active, reconcile any recovered transfer to PAUSED. Call
   navigation-enter with frontend_ready=true. It requires the current
   nonretired LOCAL/USB session, no mixed reservation, no active lease,
   and Cloud's independent game-unit EXITED proof. A failed proof blocks.
   Only afterward start/resume/read a download via the existing protocol.
2. Before *any* game preparation or launch, stop scheduling new USB
   writer work and call launch-pause with writer_quiescent=false.
   The provider persists PAUSING and revokes source admission before
   interrupting the transfer. No new read/resume/start in GAMING is
   authorized. Both cached block delivery and active child are fenced.
3. Wait until all outstanding client calls have returned or been
   discarded, no pending block can be committed, and the USB writer
   has stopped, flushed and durably recorded its checkpoint. Only then
   repeat launch-pause using writer_quiescent=true. The boolean is the
   trusted EmuELEC supervisor's attestation, not a Cloud filesystem
   observation. Cloud cannot independently observe the USB writer.
4. Poll launch-pause with that same token until phase LAUNCH_READY
   and source_quiescent=true. Cloud tests the in-flight response fence,
   exact child reaping, source idle, existing shared lease drain, and
   paused/cancelled transfer. Do not start a game on PAUSING, an error,
   missing response or a different boot/session/token. Cloud mixed
   reservation creation is additionally fenced under the original
   admission lock on legacy, direct and arcade-cache preparation paths.
   Local/USB/native launchers MUST obey this supervisor handoff; Cloud
   cannot prevent an independent privileged process starting a game.
5. Keep the writer stopped throughout preparation and gameplay. On
   exit, retire any mixed reservation through its existing contract,
   recover the frontend and verify all game children exited. Call
   navigation-return with the same token and frontend_ready=true.
   Cloud also checks its game unit EXITED, absence of mixed reservation,
   drain and paused transfer. It rotates the token and reopens browsing.
   This also cancels a launch that never took place after PAUSING.
   Resume the transfer explicitly with the epoch from status/reconcile;
   navigation-return does not auto-resume.
6. Leaving the frontend for Kodi: stop queued reads, call launch-pause
   and wait for LAUNCH_READY before releasing the gaming session.
   After existing gaming/1 recovery to NORMAL, legacy download admission
   is available again. Never synthesize NORMAL to allow downloads.

### Idempotency, recovery and failures

The supervisor must serialize launch and return transitions, and discard
late responses from invalidated tickets; a prior LAUNCH_READY is not
authority to launch after navigation-return or session retirement.

navigation-enter retries while the same daemon is armed return the same
ticket; it cannot clear PAUSING or LAUNCH_READY. launch-pause is idempotent
for its current ticket. navigation-return rotates the ticket; replay of
an old ticket is rejected. After an uncertain return response, call
navigation-status, verify identity and BROWSING with navigation_authorized
true, and adopt the current ticket. Never infer permission on timeout.

The small navigation fence lives in the existing private quiesce directory
(boot scoped). A daemon restart leaves PAUSING/LAUNCH_READY fenced and
revokes in-memory browsing permission even if the record says BROWSING.
Reconcile the transfer first. If BROWSING, repeat navigation-enter after
independent local checks; it creates a fresh ticket. If PAUSING or
LAUNCH_READY, do not replay a game launch after restart: reconcile transfer
and game, recover the frontend, then navigation-return with the current
token. A reboot or retired session invalidates every old ticket; the existing
historical recovery and gaming/1 admission still apply. No new session may
be fabricated to bypass these rules.

Result BLOCKED uses standard gaming-download/1 shape with reason:
BOOT_MISMATCH, SESSION_UNVERIFIED, NAVIGATION_UNREGISTERED, STALE_NAVIGATION,
LAUNCH_FENCE_ACTIVE, FRONTEND_UNVERIFIED, GAME_EXIT_UNVERIFIED,
GAME_RESERVATION_ACTIVE, SOURCE_UNVERIFIED, RECONCILE_REQUIRED,
INVALID_REQUEST, BUSY or STATE_UNCERTAIN; malformed state/verification
can also return MANIFEST_UNVERIFIED. Existing IPC envelope errors remain.
A mixed prepare can return DOWNLOAD_PAUSE_REQUIRED. Do not launch in
any uncertain state; retry with the same identity or reconcile.

Without the extension, downloads remain blocked inside GAMING. No
legacy client is granted a browsing ticket implicitly. The MASTER
pilot marker and runtime attestation are still required. NE qualification,
automatic private manifest distribution and physical tests remain pending.
