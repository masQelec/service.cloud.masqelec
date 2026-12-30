# R26-N22 — Gaming Manager operations

Base: Cloud cbfbbea250c633916bd60897bf9c0428da1050fc, Skyscraper
2c24a3c65cdc46697da92fac16837eb7df0de8dc (unchanged).
No device source changed.

## Ubuntu worker
The desktop can use a separate user-systemd worker with a private durable queue.
Closing the UI does not cancel it. A stopped service restarts queued tasks; only
manifest batches interrupted in progress are automatically retried. Other
operations are marked INTERRUPTED, not blindly replayed. User service starts
on login; optional systemd lingering is a separate administrator decision.
Use the result of the desired completed task to load its candidate/report.

## Manifest generation
Load an authenticated catalog commit, select all or pending and a validated
signed dependency policy, and choose unsigned preparation or explicit signing
with the existing key. Read-only mount, cache off and direct crypt plaintext
reads are required. Per-game closure, block hashes, resource revisions and
signature are checked. Valid existing signed manifests can be reused; the
signed cache is local and private. Failed dependency verification remains a
review item; no false capability is granted. A cancelled batch may resume from
its exact checkpoint. A changed input is blocked rather than silently reused.
Unsigned checkpoints are not trusted as signed manifests and cannot be published.
The existing download/1 contract does not cover ports.

## Port imports
Select a local directory containing ports/<bundle>/ and
ports_scripts/<launcher>.sh. The importer hashes and verifies the existing
files, never launches them, preserves unrelated remote files and refuses
collisions. Data is promoted before launchers. Source saves and redacted
directories are not included. The same qualification, immutable transfer
and account-writer confirmation as ROM imports apply. This is not a native
runtime certification. Existing paths outside this layout require review.

## Catalog publication
A signed local candidate and optional signed manifest batch are verified against
real resources and expected remote commit. Only immutable new objects and the
navigation pointer (plus authenticated manifests) may change. The final Git
commit has the expected remote parent; the local candidate is pinned before
push. Only the distribution repository lab/gaming-catalog-v2 is accepted,
without force or publication to 21. Explicit approval is mandatory. If a
network failure occurs during publication, inspect the saved report and remote
ref before retrying; do not generate or force-push a replacement blindly.
This does not deploy device software. Current consumer manifest admission
and native port execution require their own physical validation.

## Acceptance
Local unit and integration tests use synthetic files and a local Git remote.
Real read-only Ubuntu library validation is separate. No live account writes,
rescraping, real signing or device deployment take place during validation.
