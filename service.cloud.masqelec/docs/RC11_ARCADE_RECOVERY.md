# Cloud masQelec 2.3.43 RC11

## Gaming content

- MAME: per-game FBNeo, MAME 2003 Plus and MAME 2010.
- Neo Geo: FBNeo and MAME 2010.
- PC Engine: signed HuCard PCE with Mednafen PCE Fast.
- Unsigned dependent content remains blocked.
- Neo Geo BIOS archives are excluded from navigation.
- FBNeo BIOS: verified LOCAL_TECHNICAL.
- MAME 2010 BIOS: signed same-directory REMOTE_READ.

Prepared content:
- MAME: 463 games.
- Neo Geo: 124 games.
- PC Engine: 217 games.
- Total: 804 games, 806 files, 223 BIOS references.

## GitHub publication

- Persistent SHA256/Git SHA blob recovery receipts.
- Durable intent before blob upload.
- Remote raw-byte verification before reuse.
- Receipt retirement after grouped publication.
- Persistent Retry-After and rate-limit deadlines.
- No additional blocking sleeps.
- Existing grouped Git publication retained.
- Existing scheduler and backend retained.
- No artificial disk quota.

## Validation

- 54 targeted regression tests passed.
- Raw GitHub HTTP transport verified against a published blob.
- Physical RC11 validation remains pending.
- Prepared content has not yet been uploaded or signed.

## Remaining limitations

- Git trees and commits are reconstructed after failure.
- Unreferenced remote blobs may disappear.
- RC10 transfers have no persistent recovery receipts.
- Mount observability and PVR maintenance require separate review.
- No client rollout authorized.
