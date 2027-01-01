# GM-R07-P4 — deterministic feasibility simulation

Baseline Cloud O12-B2 `acd500616b9c64631c185d67c1798fa2b4bd1950`,
containing GM-R07-P3 `d9c53a1b66d571a74267f46bac20512c720bd28f`.
No change to the signed contracts, profiles, runtime, catalog or builder.

## Model
- Local P3 unsigned draft plus native port; revalidate V2 and exact identity,
  require unvalidated FULL defaults. Reuse `dv.plan` and
  `adaptive.background_cap` (including its actual fixed predictive ceiling).
- Independently model each declared target. Default 100 Mbps nominal, 75%
  payload efficiency, 128 MiB/s verified-read assumption, 10 ms per absent
  block, cold/warm, half-rate, competing traffic, local media active.
  These illustrative inputs are identical across targets until measured.
  They are not universal thresholds, physical predictions or hardware grants.
- Custom JSON `gaming-manager-simulation-scenarios/1` has a `scenarios` list
  with the exact fields returned under `assumptions` in a default result.
  Specify a distinct name per target; integers only. Partial cache uses
  inclusive sorted merged `cached_block_runs`, never allocations or B2 hints.
  WARM assumes full remote payload already present but still counts verified
  initial reads; actual runtime defers background while a complete VFS hint
  holds. This is not a verified-cache claim.
- Effective model rate = max(0, link * efficiency / 1000 - competing_bps) / 8,
  integer rounded down, competing rate is payload-equivalent. Serial estimate
  = missing payload transfer + verified read + assumed per-missing-block
  latency. Not actual rclone transfer accounting or measured request count.
  Background uses per-block max of serial cost and signed/Cloud cap pacing,
  divided by assumed permitted-duty fraction. Zero duty pauses; local media
  active at start defers admission. Does not model actual playback deadlines,
  contention dynamics, adaptive CPU/iowait, game engine startup or stalls.
- Admission mirrors existing Cloud conservative whole-image budget and free
  image+tree+reserve, no warm allocation credit. Unknown values stay
  UNKNOWN. Explicitly insufficient storage or link capacity, or exceeding an
  operator-supplied max preload time, recommends local/USB, not unqualified
  progressive streaming. No universal wait threshold or USB capacity claim.
- Compare FULL against P3 experiment if present; STREAM_CACHED is a purely
  hypothetical zero-preload/no-background comparison. Missing post-start
  payload and stalls remain distinct; no strategy auto-promotion. A feasible
  scenario is not a physical validation or signature authorization.

## P5 coordination with Cloud O12-C
- Accept both B and B2 provisional `gaming-runtime-evidence/1` forms, retain
  exact report digest and provenance; do not infer missing data from null.
- Require authenticated export and actual catalog/manifest/descriptor pin
  verification, including target, boot, reservation, engine, image, resource
  revision, profile revision and verity root. Deduplicate and time-bound
  capture; reject stale, unrelated, malformed or unauthenticated evidence.
- B2 context reads are partial main-task block observations including possible
  readahead, not complete game demand. Keep them separate from scheduler
  events, dropped/discarded trace windows and pre-attachment unknowns.
- B2 VFS runs are end-exclusive metadata hints, not verified hits; P4
  scenario runs are inclusive and hypothetical. Future P5 conversion must be
  explicit, bounds checked and preserve provenance. TCP deltas are process
  transport observations, not image payload or per-read attribution.
- Keep NG/NE and cold/warm evidence separate. Unknown waits/physical success
  remain unknown. No use of B/B2 for calibration in P4; P5 contract freeze,
  authenticated export and physical tests remain pending. No new schema
  extensions, signature domains or automatic validation.

## Ubuntu acceptance
```bash
bash tools/gm_r07_p4_validate.sh /absolute/private/audit
```
New private 0700 audit. Run prior P3 acceptance (42 tests), then 6 P4 tests
including byte accounting, media gating, rate/cap, storage, determinism and
invalid input. Simulate both actual synthetic P3 drafts; compare JSON bytes
and retain reports and hashes. No real ports, live state or signing.
