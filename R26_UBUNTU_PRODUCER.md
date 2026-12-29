# R26-N16-E3 — Ubuntu producer cutover candidate

Base code: Cloud 2.3.43 RC20, `a19fa2bef81c45cbcc70a1715e79d9f815963411`.
This development change never installs an addon, changes an appliance, or
pushes catalogue content. The R30 experimental download contract and the R31
Kodi priority changes are inherited, not replaced.

## Responsibilities

- Distribution: `masQelec/cloud.masqelec`, `lab/gaming-catalog-v2`.
- GamingCloud/OneDrive: ROMs, BIOS, ports and ports_scripts. The producer
  reads names/stat only for this inventory cut. Editorial media is not stored
  on OneDrive by this workflow.
- Ubuntu: inventory and editorials, verification, signing and atomic Git
  publication. Local preparation, signing and commit creation are separate.
- MASTER and CLIENT: identical navigation synchronization from GitHub.
  Device roles still govern multimedia maintenance and the local R30 pilot;
  those roles and contracts are unchanged.
- Branch `21`: multimedia, firmware, PVR and rclone; not changed.

## Device behavior

The navigation scheduler exclusively runs `gaming_navigation_sync`. It
does not scan the Gaming mount, read the editorial inbox or use a legacy
publish token. The optional legacy C12 configured runtime also becomes a
consumer. Old producer configuration fields are inert; no credentials or
keys are removed in this candidate.

Without an explicit read token, the consumer reads the fixed public raw
GitHub branch instead of the rate-limited Contents API. With a read token
it uses the existing Contents read adapter with writes disabled. The signed
binding, index digest, resolver and monotonic local floor are unchanged.
Persistent images are content-addressed and re-used; interrupted sync retains
the old active signed view and already verified cached media. Quiesce guards
now reach media reads and activation. Raw CDN latency/availability and the
first full media synchronization must still be physically measured.

## First cut (pinned, not a general unattended publisher)

The first cut must reproduce the real R26-N16-E2-FIX1 preview:

- Git parent: `a03f8048529df7ecb44c88a23c1fc22c50222ae0`
- Baseline navigation revision 15:
  `f7bdec348cac149f247f4daf82620f54d60829509f2036a2f5d2cc9f302ce73e`.
- Snapshot: 3489 games, 3435 editorial rows, eight pinned C13/2 batches,
  9722 unique images (449373203 bytes).
- Candidate revision 16:
  `9eb1c5382ab5166160bfa21807a5a86f772afaa011c055fc5453aa5470daf3b5`,
  4791635 index bytes.
- All resource revisions and resolver paths remain unchanged.
- Public key pin and signature domain are obtained from the same existing
  Cloud implementation. The historical literal backslash-zero domain is
  intentionally not changed.

Run with the Cloud source and tools on PYTHONPATH. Set `DIST` to the local
distribution clone, `PUBLIC` to the existing pinned public key, and
`STAGE` to a new private directory outside the clone, mount and scraper tree.

```sh
export PYTHONPATH="$CLOUD/service.cloud.masqelec:$CLOUD/tools"
python3 "$CLOUD/tools/gaming_ubuntu_stage.py" prepare \
  --dist "$DIST" --public-key "$PUBLIC" --stage "$STAGE" \
  --mount "$HOME/GamingCloud" \
  --base "$HOME/GitHub/gamingcloud-scraper/skyscraper"
```

Preparation rechecks inventory before freezing the cut, applies the real C13
merge, materializes only new immutable media objects, verifies all image
references, and checks the exact pinned candidate. Re-run `verify` with
the same DIST/PUBLIC/STAGE to verify the materialized stage. No remotely
visible manifest or binding is emitted by preparation.

## Separate signing and commit (NOT execute until authorized)

Once the real private authority is securely available in Ubuntu and its use
has been authorized, `seal` creates a signed manifest and binding in a new
private directory. The private key remains outside both the Git checkout
and all stage directories. Use `--key-directory` pointing to the private
0700 directory containing the existing issuer's 0600
`navigation-signing.pem` and `--authorize-local-signing`.
No key transfer is provided or performed by these tools.

```sh
python3 "$CLOUD/tools/gaming_ubuntu_stage.py" seal \
  --dist "$DIST" --public-key "$PUBLIC" --stage "$STAGE" \
  --sealed-dir "$SEALED" --key-directory "$KEYDIR" --authorize-local-signing
python3 "$CLOUD/tools/gaming_ubuntu_stage.py" local-commit \
  --dist "$DIST" --public-key "$PUBLIC" --stage "$STAGE" --sealed-dir "$SEALED"
```

The second command verifies all referenced objects and binding and creates a
single local Git commit with a temporary index, inheriting the exact pinned
parent tree. No ref updated, no checkout changed, no push. The reported
commit SHA is the candidate for a subsequent explicitly authorized handoff.
Historical media and navigation generations stay present. New revisions
must always be fast-forward from the actual current remote; never force-push
or overwrite a competing publication. No ACK is emitted before remote
publication verification.

## Release gates still pending

1. Verify the real stage in Ubuntu and test raw GitHub read + signed baseline.
2. Coordinate actual MASTER consumer upgrade and revoke/remove only the old
   Gaming publication credential. Do not remove the navigation private key
   from MASTER prematurely: R30 on-device download-manifest preparation
   still uses it. No dual active catalogue writers.
3. Confirm redistribution authorization for editorial media before any
   publication; retain historic metadata. Coordinate signing authority and
   signed local commit, then publish only by separately approved fast-forward.
4. Physical NG and NE consume the new signed generation (offline retention,
   incremental changes, priority, R30, multimedia and Tvheadend).
5. Generalize the pinned producer to future confirmed inventory/editorial
   cycles, including addition/update and two-cut deletion safety, before
   enabling its automatic schedule. The first-cut utility deliberately
   refuses changed inventory/revisions instead of guessing.

## Evidence

Synthetic Git repositories and an Ed25519 test authority verify the stage,
signing, local commit, preservation of old objects, tamper rejection,
consumer-only configuration, cancellation and cache resume. No actual
private key, catalogue payload, token, or distribution write is included.
The source ABI/schema/path and the prior R30 download manifests are retained.

Regression comparison in the local Python 3.12.16 non-root sandbox:
unmodified RC20 ran 3628 tests (50 failures, 509 errors, 3 skips); the
candidate with the initial nine new tests ran 3637 with the identical
failure/error test-ID sets. The later two new local-commit/cancellation
tests also pass in the final dedicated suite (11/11). This is not a full
green release qualification. Directed navigation, backend preflight,
GitHub, download, backend catalogue, R31 library priority, editorial
contract and C13 tests pass (two retired C13/1 cases skipped). The C05B
socket integration test also fails on the unmodified baseline in this
non-root sandbox; physical verification remains required.
