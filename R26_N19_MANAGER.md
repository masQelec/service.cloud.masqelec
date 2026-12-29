# R26-N17/N18/N19 — masQelec Gaming Manager

Development base: 1f293db436723c10d296aa06e538c0c34f5965c5.
Skyscraper companion patch: cd94fee (existing GamingCloud editorial worker).

## Ownership and security

Ubuntu produces; MASTER and CLIENT consume Gaming navigation from
masQelec/cloud.masqelec, lab/gaming-catalog-v2. Branch 21 is untouched.
OneDrive is the resource store (ROMs/BIOS/ports). Compatibility and execution
belong to EmuELEC. No runtime or pilot markers are changed by Manager.

Use the actual private rclone configuration discovered from the mount. The
existing account fingerprint recognizes crypt -> OneDrive; never print tokens,
passwords or config. Manager requires RO FUSE plus rclone --read-only and
cache mode off before import, signing or manifest generation. Historic VFS
metadata must be verified clean. Import additionally needs the existing real
synthetic probe PASS receipt for this account, exact plan SHA, explicit import
approval, and operator confirmation of exclusive account writing. All Manager
jobs and the adapted scraper share the fixed flock in
~/.config/masqelec/gaming-producer/qualification/import.lock. The direct rclone
children inherit this lease. This fences cooperative local jobs; it is NOT a
distributed lock in OneDrive. Disable every other writer before real imports.
Do not remount while an active transfer or dirty VFS cache exists.
No physical change or import is authorized by the validation script.

## CLI (PYTHONPATH=service.cloud.masqelec:tools)

- plan --source DIR --platform gba --output NEW_DIR
  Inspect source, hash, distinguish NEW/IDENTICAL from conflicts and unsupported
  compound files. If directory contains platform subfolders, omit --platform.
- import --plan PLAN --sha256 APPROVED_HASH --probe UUID
  --authorize-import --confirm-exclusive-account-writer
  Explicitly changes GamingCloud. Do NOT invoke as part of this milestone.
  No overwrites; immutable staged plaintext hash, readback and replay. Compound
  disc sets and ambiguous/archive/unknown formats remain review-only.
- catalog --dist REPO --ref FULL_GIT_SHA --public-key KEY --output NEW_DIR
  [--batch DIRECTORY ...] [--preview-rw]
  Direct inventory via crypt with nanosecond revision, signed baseline verified,
  old identities retained, missing games block. Actual C13 merge/media checks,
  dedup and double inventory. --preview-rw only produces an unsigned preview,
  requires observed clean inventory/cache, cannot attest exclusion or sign.
  Without it the mount must be RO/cache off. The output supplies mapping.json
  for Skyscraper and a candidate index/resolver. Optional
  --key-directory PRIVATE_DIR --authorize-sign uses existing pinned signing key;
  never creates a new key. Signing outputs local manifest and binding, no push.
  Review report.json before treating staging as complete.
- scraper-preview --planner SKYSCRAPER/tools/gamingcloud-planner.py
  --database EXISTING_DB --mapping MAPPING --output NEW_DIR
  Actual planner reconciles a consistent SQLite copy, not real state.
  No ScreenScraper requests. READY items with same revision remain untouched.
- manifest --dist REPO --ref FULL_GIT_SHA --public-key KEY
  --policy PRIVATE_SIGNED_POLICY --policy-sha256 EXACT_SHA
  --game gc-... [--game gc-...] --output NEW_DIR
  [--signing-key EXISTING_PRIVATE_KEY --authorize-sign]
  Validates pinned key/binding and signed dependency policy. Hashes selected
  exact closures, directly through crypt. Uses existing R30 build/sign/matches
  without changing schema, domains, 1MiB block size, or admission. No implicit
  dependency inference. Unsigned output is not consumable; signed output uses
  gaming/download/v1/gc-...json. Supply the currently authorized policy snapshot
  (no key transfer), not an old signed policy. No publication implemented here.

The companion worker consumes --ubuntu-mapping PATH --mapping-sha256 SHA,
requires read-only ROM mount and shares the Manager lease. It no longer needs
a MASTER inventory for real scraping. The existing pinned binary, exporter,
quota, per-game revision fences, C13 receipt recovery and filtering are retained.
The exporter is used read-only from EmuELEC; no EmuELEC source modification.
There is no rescraping in this validation.

Future device administrative receive can explicitly select --github with
--receive GAME_ID; default legacy receive remains unchanged, preserves R30.
The role, pilot-disabled check, active ledger check, authenticated envelope
and live Store closure still apply. No automatic provider activation,
client download enablement, GitHub push or background device sync is added.

## Tests and limitations

Local synthetic crypt backend exercises actual rclone data encryption,
interruption/replay, collision protection, direct revisions and block hashing.
Synthetic Ed25519 keys exercise actual navigation and R30 verification;
the operational key is neither accessed nor moved. The real Skyscraper planner
runs against a database copy using a fixture READY entry and a new platform.
Real OneDrive RO handoff, external writer exclusion, actual signing authority
on Ubuntu, first full live preview, and physical NG/NE must be validated on
the user's systems. The previously accredited MASTER pilot is not redeployed.
A full GUI, automatic publication/CAS of generic staged generations and
automatic retrieval of all download manifests are future work; the current
CLI is the reusable engine and stages/verifies data without publishing.
