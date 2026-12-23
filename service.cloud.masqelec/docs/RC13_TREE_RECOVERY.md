# Cloud masQelec 2.3.43 RC13

## Real GitHub failure

Git Data API accepted GET requests for recovered immutable
blobs, but rejected tree creation with HTTP 422:

tree.sha 12a9cd2159a9f02a72b015277c84c3ec8323d94e is not a valid blob

The affected image was 47382 bytes.

Re-registering only that blob preserved its Git SHA.
The complete tree containing 492 images was subsequently
accepted with HTTP 201.

Diagnostic tree:

d89194f5558d384c2262563bc8e01e2484b53356

No commit or branch update was performed during diagnosis.

## Implementation

- Structured HTTP 422 classification.
- Strict rejected SHA validation.
- Shared tree repair for media and navigation objects.
- Local content integrity verification before retransmission.
- One repair per rejected SHA per transaction.
- Authorization guard before repair and retry.
- Persistent recovery receipts retained until publication.
- No arbitrary remote error messages in logs.
- Separate recovered, uploaded and repaired counters.
- Existing publication return contract preserved.
- Grouped commits and non-forced reference updates.

## Deployment

The candidate remains version 2.3.43.
The existing persistent backend and Gaming IPC contracts
remain unchanged.

No new service, mount, process or storage quota is introduced.

MASTER NG deployment and editorial completion remain
subject to physical verification. CLIENT rollout is not
authorized.

## Final RC13 validation

Gaming regression: 320 tests, 317 passed, 3 skipped,
zero failures and zero errors.

The isolated firmware test test_production_disabled
fails identically in RC12 and RC13 after normalizing
the extracted baseline permissions.

The full historical regression remains unresolved.
Its original comparison was affected by permissions
in the extracted RC12 baseline.

RC13 is approved for physical MASTER validation only.
No CLIENT rollout is authorized.
