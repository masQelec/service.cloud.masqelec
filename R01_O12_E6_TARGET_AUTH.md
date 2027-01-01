# R01-O12-E6 — scoped authorization and diagnostic pilot readiness
Baseline 2e5bf477395c665b055b6b7126eb0b5e1b19169e: operator Ubuntu 210 PASS,
MASTER NG read-only PASS, 8 rclone mounts, unchanged mount fingerprint,
TVH and library services active. Concurrent GM-R10-FIX1 commit
f46b9f3a88fc0ce545b49f5f449bad04c8fb7351 preserved as parent (disjoint files).

New operator staging pins carry schema squashfs-authorization/2 and exact
target in existing private record paths. Existing v1 records are only NG,
without migration or rewrite. Wrong target/unknown schema/extra fields fail
closed in live marker, persistent restore, configured descriptor selection,
identity audit, and explicit local O12 retry; disarm checks both scopes before
deleting either. NE remains read-only and unqualified: a target pin alone
cannot enable a runtime. Do not downgrade runtime after a v2 pin is staged;
old implementations reject the extra fields. No live pin was created.

Corrected intermittent initial PREPARING reply race: worker could publish
progress tied to a descriptor before the parent replied using its pre-binding
snapshot. Capture the initial reply before submitting the job; subsequent
status retains strict descriptor matching. Regression forces progress before
submit returns; 50 repetitions passed after fix (2/50 failures before).
A3 SQLite test snapshots explicitly close connections; production sidecar
read-only connection also closes on PRAGMA failure. Python 3.14 warning
elimination requires Ubuntu repeat; source tests run on Python 3.12.

NG kernel evidence: block queue, read/pread/readv/preadv entry/exit and filemap
add/delete available; mmap/mmap2 and FUSE request events UNKNOWN. I/O pressure
UNKNOWN. Device counters and format presence do not certify per-port logical
reads, per-image payload attribution or cache hits. Keep UNKNOWN; no estimator
may label these as OBSERVED, and no certified optimized profile can follow yet.

Next physical window (not authorized): single NG diagnostic feasibility pilot,
with independent operator save backup/verification and media observation,
approved exact port/profile/boot, normal teardown, local-only evidence. Do not
arm export/delivery, run an optimized profile, evict global caches or restart
multimedia. If diagnostic requires legacy local sealing with existing HMAC,
separately approve the local-only marker protocol; remote delivery stays HOLD.
Only expand to paired cold/warm baseline/capture sessions after attribution,
cache basis, gameplay readiness, and safety evidence are demonstrated. NE
requires its own read-only audit and physical qualification; no extrapolation.
No physical validation or catalog/profile publication granted.

Source-snapshot laboratory: 212 targeted tests PASS on pinned A3 ZIP; no
device changes. Independent concurrent Manager changes not re-tested here.
