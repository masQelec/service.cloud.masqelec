# Cloud masQelec 2.3.43 RC12

## Publication improvements

- Persistent blob recovery wired into the autonomous backend.
- Mandatory recovery for grouped GitHub publication.
- Durable intent before blob transfer.
- Recovery of previously transferred immutable Git blobs.
- Verification of recovered content and Git object identity.
- Recursive media tree snapshots with bounded responses.
- Safe fallback for truncated or oversized recursive trees.
- Immediate publication progress logging.
- Outer catalog dispatch interval reduced to 15 seconds.
- Persistent publication schedule remains 300 seconds.
- Existing HTTP backoff and admission barriers preserved.

## Compatibility

- Existing Gaming IPC contracts preserved.
- Navigation v1 and C13/2 preserved.
- Persistent read-only media projection preserved.
- No new daemon or FUSE mount.
- No artificial accumulated disk quota.
- No changes to OneDrive credentials or multimedia mounts.
- MASTER-only candidate; client rollout not authorized.

## Regression baseline

RC11 and RC12 reproduced the same two C13/1 failures:
AssertionError: No publication proposal.

The two tests depend on the retired legacy publication
proposal and platform ZIP workflow.

Their original source is preserved and explicitly skipped.
The corrupted-stage rejection test remains active.

The current navigation suite covers editorial merge,
authorization, immutable media validation, commit failure,
retry before ACK, and atomic catalog activation.

## Pending physical validation

- Actual recursive GitHub tree requests.
- Recovery of blobs from previous publication attempts.
- Autonomous reload on MASTER NG.
- Completion of the pending editorial batches.
- Preservation of active multimedia and GamingCloud mounts.

The legacy blob probe is enabled temporarily to recover
previously transferred content. Review its continued use
after completion of the affected editorial batches.
