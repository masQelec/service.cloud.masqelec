# R01-O12-E6-G / GM-R11-FIX6 — development candidate

Parent 95b4d13cab20efe6a7bf5c6dbc4ae7e50e6ae4f2 (Manager hotfix preserved).
Scope: consumer/staging/publishing validation and offline calibration drafts.
No publication, device activation, catalog changes or credential handling.

## Native editorial
The authenticated navigation index still binds every field to its generation
and signed resolver binding. Its native row must retain gc_id (map key),
platform, format, availability and resource_revision. Only title, description,
images and nav.EDITORIAL may differ; values and image descriptors are validated,
unknown keys and relative_path are rejected. The separate native envelope must
authenticate against the new generation, preserving its entire technical port
body. Old envelopes are not accepted for new generations. Existing session
pins are not rewritten; new sessions use the new authenticated generation.
The ordinary ROM resolver and full-row producer carry-forward API are unchanged.
Manager still owns editorial input/merge and signed candidate construction;
bilateral tests on the actual candidate and consumer upgrade precede publication.

## E6-G
Warm/cold diagnostic: 16.88 vs 118.86 s preload, 512 MiB each; cold runtime fault
cause was not captured; no scheduler read failure, but that does not prove a
normal exit. Keep fault handling and cleanup fences; log a bounded allowlisted
reason (no raw exception) and include it in the transient projection marker.
No evidence wire change. Sample on existing background guards during pressure
pauses, after identity and volume checks. Blocking kernel I/O still cannot
provide periodic guarantees; no claim of exact port-read attribution.

The offline optimizer uses all comparable cells for minimum cache budget,
maximum reserve and memory-budget checks; mismatched signed profiles do not
supply resource assumptions. Qualified same-target runs provide per-replicate
first-five-second logical-demand preload coverage for counterfactual strategies.
This is not a cache-hit metric, startup guarantee, latency prediction or
physical validation; repeated demand is not unique payload. Counterfactual
background rates never exceed the current signed cap. Inadequate evidence
retains conservative fallback and original signed descriptor. No NG-to-NE
extrapolation. Full preload remains subject to resource and physical gates.

Validation: source-snapshot targeted lab using pinned A3 ZIP; Ubuntu must run
the candidate script from the full Git tree with native Python and sqlite3.
MASTER read-only preflight only. No raw artifact transfer, real receiver import,
automatic delivery, instrumentation activation, profile signing or publication.
No changes to EmuELEC, Skyscraper or Galaxy image.
