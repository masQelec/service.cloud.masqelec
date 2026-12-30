# GM-R01-C1-FIX2 — Ubuntu mixed navigation
Base: 9b9244a18e668a1ad97427bbdbdae3cedbe1088f.

* Read both navigation contracts. A native row requires the generation-bound
  native envelope, verified by the existing gaming_native_navigation.verify_parts.
  Ordinary resolver validation and both authority pins remain unchanged.
* The desktop displays native rows without inventing a ROM path. Scraper mappings,
  inventory comparison, ordinary download closure and the producer's live ROM
  fences remain scoped to ordinary resolver entries.
* Unsigned previews may inherit but not add, remove or change native rows.
  A new ordinary generation re-signs the same existing authenticated port (including
  an optional legacy sidecar) under the existing authority. Publication preparation
  checks port equality, allowed changed paths, signed readback and live ordinary
  identities. No remote ref changes from local preparation.
* Generic native editorial edits, scraper, retirement and ROM-download requests are
  refused; existing native registry fixes the complete SMG row and title. Changing
  these requires a coordinated native-manifest/consumer contract, not relaxed
  resolver validation. Native launch/download and payload accreditation are not
  expanded; signed envelopes preserve existing identity, not current live availability.
* Fixed R26 initial revision-16 migration functions are deliberately unchanged.
  G6 remains the dedicated native-addition path. No catalog publication or service
  restart is performed by this source change.

## Validation
Run on an isolated source export on Ubuntu using the existing real public key.
The synthetic GM-R01 tests use real Ed25519 signatures and real local Git objects,
but the test-only registry admits a synthetic port. Actual fixed SMG registry
and revisions 16/17 require the Ubuntu read-only check.
Set PYTHONDONTWRITEBYTECODE=1 and
PYTHONPATH=service.cloud.masqelec:tools:tests.
Run unittest discover -s tests -p test_gm_r01_mixed_manager.py, along with
existing R26 Manager/native/navigation regressions. For actual G6 tests set
NATIVE_INVENTORY to the accredited inventory, and R26_SKYSCRAPER_PLANNER to the
qualified planner. Use xvfb-run for GUI tests when available.
Do not activate the workspace or use production keys for synthetic tests.
