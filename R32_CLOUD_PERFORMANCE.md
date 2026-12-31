# R32 Cloud — persistent catalogue and IPC performance (MASTER NG candidate)
Base: branch 21, 461035c16b2066cefe2dad0ea51191ac5b9d2960.
EmuELEC ACK FIX3/FIX4, 1.0.50 d9f23e3ed50cb5534080d752b1bae46a619056fb.

## Findings and changes
- A peer-aware editorial pin used to bypass the shared snapshot scope and
  call Store._read_uncached while holding the media transaction lock. It now
  shares Store._read_locked with ordinary readers without recursive locking.
- Embedded native sidecars are authenticated with the atomic navigation
  view; normal IPC and sync do not repeat verification of the full signed
  index/resolver. Native provider/owner reuse the cached authenticated
  document; standalone verification and independent worker admission remain.
- The editorial receipt and descriptor map are parsed once per snapshot /
  receipt identity. A directory-relative metadata check still proves the
  presence and exact identity of each image at acquisition (no payload
  reads). This deliberately preserves detection of in-place mutations,
  missing files and symlinks. No watcher or additional database.
- Unchanged remote navigation checks the small remote manifest only,
  never downloads index, resolver or sidecar. Images repair on demand.
  Existing signed activation, revision floor, pending recovery and
  shared persistent cache remain the authority. Cold backend restart
  authenticates the local snapshot once, even offline.
- IPC operation stages and wire encode/send times are recorded with bounded
  windows. Admission measures drain, Kodi jobs and download barrier.
  No timeout, role, peer, session, reservation or mount policy changes.
- Existing catalogue worker gates on NORMAL and defers routine work during
  Gaming. No SquashFS, PACK, rclone, firmware, media mounts or save changes.

## Additive IPC contract (coordinate activation with EmuELEC)
Negotiate through transport/1 capabilities. Existing operations and replies
are unchanged when using legacy request forms.
Protocol gaming-navigation/1 (all operations are read-only):
- request {"operation":"status"}: OK + manifest, native (bool),
  editorial_revision (navigation revision; not an independent revision),
  native_revision (resource revision or null). UNAVAILABLE if local
  authenticated view is absent. No network/mount probe.
- request {"operation":"view","generation":"<64 hex>"}: UNCHANGED +
  manifest when identical; otherwise ordinary full view. Omitting
  generation retains existing semantics.
- request {"operation":"changes","generation":"<64 hex>"}:
  UNCHANGED, OK + manifest/upsert/removed, SNAPSHOT_REQUIRED + manifest,
  or UNAVAILABLE/BLOCKED. upsert maps stable game IDs to complete public
  rows; removed contains IDs. New vs modified is determined by the
  consumer's existing IDs. Only the immediately previous generation is
  retained, in a private bounded changes-v1.json alongside the existing
  view. On activation failure/recovery, a mismatched target or missing
  transition produces SNAPSHOT_REQUIRED; does not expose unpublished rows.
- Consumers apply changes to their persisted **public index** transactionally,
  then verify canonical byte size and SHA256 against manifest before commit.
  If mismatched, request full view and keep last valid local library.
  Never remove USB/LOCAL origins when a CLOUD row disappears. Do not treat
  a cached Cloud game as LOCAL. Notify ES only of actual affected IDs.

A no-change startup requires only status; conditional view and changes
are optional. Consumer must adopt this protocol to eliminate wire transfer
and repeated EmuELEC-side sidecar processing. No push notification introduced:
one status check during startup/return, or low-frequency checks while
browsing; do not query continuously during games. Producer-side GitHub
delta distribution across multiple revisions is **not** implemented by
this consumer change: a changed remote generation still downloads its
signed full index/resolver and, if present, the generation-bound sidecar;
images already present are reused. Coordinate signed remote deltas with
Gaming Manager separately; do not invent a parallel publication format.

## Verification
Targeted real signed navigation/native catalogue tests run with accredited
inventory; synthetic benchmark uses 3490 rows, 10470 local images, five
samples per operation. Host median ms: uncached auth 150.799; status 0.090;
conditional view 0.068; previous pin verification path 317.685; new 41.399.
The benchmark does not include durable pin creation or socket transfer
and is not MASTER NG performance qualification. No gaming data sent.
Run:

    export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests"
    python3 tools/benchmark_r32_cloud.py
    python3 -m unittest -v test_r32_cloud_performance

Physical goals: compare the same revision and EmuELEC release on cold
and repeated start; measure IPC stage/encode/send, actual pin result,
CPU during same scene, return to Kodi, service and mount preservation.
MASTER NG candidate only; NE physical, clients and production HOLD.

Full host regression: 3910 tests, 3888 successful, 16 skipped, six
failures. All six reproduced individually on the exact unmodified remote
baseline: five cloud daemon and one gaming catalogue runtime socket tests,
because AF_UNIX creation is denied by the host environment (EPERM).
Supplementary targeted tests after final edits passed, including the
native inventory and Gaming Manager. Full Ubuntu regression, real FUSE
and MASTER NG physical measurements remain required before release.
