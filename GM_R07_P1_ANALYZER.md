# GM-R07-P1 — Automatic Port Analyzer

Base: Cloud R01-O11-D2/D3 `7c163d3240ce8877d09237fa5d195363446dadec`,
descendant of Ubuntu-tested GM-R07-B-FIX1 `0f424ba4cff7f46debd77ab051827d2c3a4f0297`.
No change to the shared descriptor, runtime, signing, catalog, or existing builder.

## Scope and contract
- Read an unsigned native port draft and the existing local GM-R07-B bundle.
  Reuse native inventory/engine/target validation and SquashFS V2 geometry.
  Recheck inventory identity, image SHA-256 and exact 4 MiB hashes, tree length
  and SHA-256. The builder is responsible for matching extracted resources and
  verifying DM-Verity; P1 hashes only check against the local report, not a
  signed trust root or independent extraction. No new integrity scheme.
- Emit deterministic canonical JSON `gaming-manager-port-analysis/1` with
  port/variant/resource/engine/image/tree identity, counts and bytes by resource
  type, largest/empty files, startup path-token candidates, physical image
  geometry, target declarations, minimum image+tree storage, nominal reference
  link and ideal lower bound on transfer time. No timestamp or host path.
- File classification is extension-based; startup hints use generic path tokens.
  Opaque formats remain unknown. No assumption about runtime access order,
  compressed payload contents, physical extents or actual hardware availability.
  Physical file mapping is PENDING_P2; no guessed priority indices.
- 100 Mbps is configurable and nominal; storage figure excludes runtime,
  filesystem overhead and reserves. Measured rate and budgets remain unknown.
  NG/NE are separate declared targets, not runtime grants.
- Output is unsigned/unpublished, GENERATED and validated=false. No final
  execution strategy, profile revision, signature or publication in P1.
  P3 will generate conservative profiles using shared sq.profile/dv.plan;
  P4 models effective rates and storage; P5/P6 require agreed Cloud evidence
  identity and provenance. No game-specific rules.
- Existing native V1 signing is pilot-pinned; generic draft validation is not
  generic native signing authorization. P7 must address the registry and
  authenticated linkage with Cloud before publication. Background priorities
  are already supported by V2 and must remain signed and ordered.

## Ubuntu acceptance
Use a new private audit directory (0700) and an isolated checkout:
```bash
bash tools/gm_r07_p1_validate.sh /absolute/private/audit
```
The existing 24 builder/foundation/verity tests must pass with real tools.
Four analyzer tests plus five predictive tests must pass. Analyze both real
synthetic bundles using the same port draft, require identical output, retain
JSON and hashes. Negative fixtures include corrupted image/tree, inventory
mismatch and symlink; these fixtures are not real SquashFS images. No access to
Galaxy, catalog, active workspace, services or private keys.
