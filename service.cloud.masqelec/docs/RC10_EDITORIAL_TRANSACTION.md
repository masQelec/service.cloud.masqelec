# Cloud 2.3.43 RC10

## Changes

- Grouped immutable navigation publication using Git Data API.
- Reuse existing resolver, binding and index objects.
- Preserve manifest-last publication and authenticated activation.
- Reuse verified editorial media from the local producer inbox.
- Avoid redundant remote media payload downloads on MASTER.
- Preserve CLIENT media synchronization.
- Improve HTTP diagnostics without exposing credentials.
- Extend HTTP write timeout to 90 seconds.
- Preserve existing IPC, multimedia and storage contracts.

## Validation

- 62 regression tests passed.
- Six grouped navigation transport scenarios passed.
- Python AST validation passed for 233 addon files.

## Remaining limitations

- Original RC9 HTTP failure cause was not retained.
- Recovery is idempotent, not fully checkpointed.
- Physical publication and editorial ACK remain pending.
