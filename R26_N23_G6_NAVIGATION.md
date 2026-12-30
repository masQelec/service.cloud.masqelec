# R26-N23-G6 — signed navigation candidate, runtime HOLD

Cloud source base: 606ff8356556657fdbecb1e9aa349d4a7f30434d.
Distribution base: c26a08fcf1329f52375310d9553d97ad077ce2af, revision 16.
Coordination: E2 ACK from EmuELEC (E1 cea53df0ea09fb63b7fe463fa3c346a70427351c).
No changes to firmware, Kodi, PVR, devices, mount, signing trust, or active workspace.

## Implemented
- G6 separate local producer reads the signed G5 sidecar and verifies its
  original navigation binding. Reuses all 2,376 file hashes and 79 directories.
  No ROM reads, scraping, engine rebuild or inventory rebuild.
- Deterministic identity gc-ad2a618c077dfc0c78e4b189167d1b50 and local identity
  np-ef033478f04ee2656decc40cd2d52a50 for RMGE01-r0-s1.
- Adds one native navigation row: ports/native, UNVERIFIED, exact port revision,
  title, empty description and images. No synthetic ROM path.
- Re-signs the navigation binding and G2 envelope against revision 17.
  Existing assets and rows are byte-for-byte unchanged as Git objects / JSON
  values respectively. Only the manifest and four new immutable objects change.
- Separate strict candidate reader authenticates both signed objects and checks
  exactly one native row against the sidecar; ROM resolver covers ordinary
  entries only. Output is a pinned local Git candidate, never a push.
- The real key is accepted only at its authorized local location, with existing
  public pin and key pair. Tests use disposable signing keys.

## Compatibility and hold
The current legacy resolver requires paths for *all* rows. That contract
cannot accept a native row without a fictitious path. Do not publish revision
17 to lab/gaming-catalog-v2 until consumers are compatible. No automatic
workspace activation or use of this candidate by the existing GUI.
Ordinary revision 16 semantics remain untouched. Existing runtime capability
flags remain false. No new socket or daemon.

This change is not full G6 runtime integration. Remaining: authenticated
activation and ordinary/native consumer separation across all index users,
mixed admission + lease + attach + journal and historical recovery, worker
lifecycle and read guard, actual FUSE and NG measurements, E2 frontend
integration, block-hash download contract, independent NE validation.
No native-tree/1 grant or USB download authorization yet.

## Ubuntu: prepare only
Use a clean independent source checkout at this candidate commit, not the
installed worktree. Run the tests with PYTHONPATH as in G3. The producer
requires exact distribution head c26a08f..., checks it again before recording,
and will stop if it changed.
```bash
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests"
export PYTHONDONTWRITEBYTECODE=1
python3 tools/gaming_native_navigation.py \
  --dist "$HOME/GitHub/cloud.masqelec" \
  --public-key "$HOME/.config/masqelec/gaming-producer/navigation-public.pem" \
  --signing-key "$HOME/.local/share/masqelec/gamingcloud/keys/navigation-signing.pem" \
  --output "$HOME/.local/state/masqelec/g6-native-candidate-$(date +%Y%m%d-%H%M%S)" \
  --authorize-sign
```
Only after checking the signed report may a separate compatibility gate be
planned. Never push this candidate or activate it on a device with this code.
