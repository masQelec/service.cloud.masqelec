# GM-R09-E6-A4 — offline calibration consumer

Baseline: 80e4d2063556cf0af6df8758a17a6199f82f9950 (branch 21).
Wire proposal preserved verbatim in GM_R09_E6_A3_WIRE_CONTRACT.md.
Cloud fixture manifest SHA256:
`0d0e912cf2eb5bc42c5e0139fdf9122c1723fed7f6ba22f26317ea00a8ff556c`.

## Implementation
- Strict closed-object semantic validator, exact canonical bytes, bounded arrays, integer-only
  fields, source/scope/coverage validation, block geometry, ordering, quality and artifact quotas.
- Parent reread from the existing P5/R08 ledger; independently authenticate via O12 verifier
  and Manager pins, check exact parent envelope digest, match producer/key/target. No new key.
- Sidecars and their separate HMAC receipts commit atomically in a separate table of the same
  private SQLite ledger, using P5 FULL synchronous/DELETE transaction; existing evidence, drafts
  and legacy delivery receipt tables and wire formats are unchanged. Exact retry compares all
  bytes and preserves first receipt timestamp. Conflicts and invalid payloads fail closed.
- Raw references remain PENDING; optional byte verification is local only. No raw transfer,
  persistence or availability inference; no SSH routing/activation. Public fixture key is rejected
  explicitly by the local CLI. Tests use disposable private directories.
- Offline review re-authenticates the stored sidecars and ACKs. Uses P6 signed descriptor/catalog
  binding, P3 conservative PRELOAD_FULL and P4 model including cold/warm, slower link and
  competing traffic. Source scopes are not added; rates derived only with equal full-session
  observed coverage. No inference from interface/TCP totals.
- Candidate background ordering requires known budgets and observed measurements, clean
  complete capture, consistent 100ms logical demand, three matched independent repetitions
  of both baseline and instrumentation for cold and warm cache with the same scenario/workload/
  coexistence and same cache basis within each comparison. Provisional overhead limits 3 CPU
  percentage points / 5% start latency; no multimedia, Tvheadend or save regressions. Targets
  isolated; no NG-to-NE extrapolation. Keep existing initial plan and content identity; change
  only background priority for an existing non-full schedule and increment profile revision only
  if that draft changes. No promotion from full preload in this phase.
- Storage budget is a constraint; minimum free is a required floor, NOT a measurement of
  available free space. Simulations retain UNKNOWN for actual free space. Known insufficient
  budget recommends local/USB. Model outputs are estimates, not physical validation.

The existing R08 queue and real O13 receiver are deliberately not extended with a new action
until the bilateral contract audit. The module provides an explicit offline API and CLI, not an
activated receiver. It does not collect physical traces, deliver remote evidence, verify raw
capture availability, sign or publish. No production approval is implied.

## Reproduce
From a detached checkout of the candidate:
```bash
bash tools/gm_r09_e6_a4_validate.sh /absolute/path/R01-O12-E6-A3-contract-fixtures.zip
```
The original archive is required; no generated substitute. The tests verify all SHA256SUMS,
the independently pinned manifest, legacy ACK compatibility, all eleven vectors, semantic
negatives, artifact availability/integrity, conflict/rollback, interrupted process recovery,
deduplication and separate NG/NE candidate selection.
No installed state, live ledger, editorial database, production credential or GamingCloud
mount is used. Physical validation, transport, signing and publication remain HOLD.
