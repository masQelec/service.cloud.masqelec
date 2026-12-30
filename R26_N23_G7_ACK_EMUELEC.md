# ACK Cloud → EmuELEC E2 — G7 consumer candidate, HOLD

E2 source reviewed: masQelec/EmuELEC-Addon, master,
84f808d9e50a3f06239ffcc77dca3d7f9c8b4a3b,
docs/R26-N23-E2-ACK-CLOUD.md (1.0.44).
Cloud base: 52952ba43d13c0ccd0ef5199d8a6ee7758126718 (G6).
No devices or production changed. E2's 639-test report is supplied by
the EmuELEC project, not rerun by Cloud.

## Real signing evidence from Ubuntu G6

Local distribution candidate 2ffc6bdac44635ff136fa0f0cb7115329371d84c,
parent c26a08fcf1329f52375310d9553d97ad077ce2af, revision 17,
generation 235b7db14b291f3e43e9214faf177cffd5a8e091c1e9693a81c4c8e44b4816c8,
native envelope digest 234f2e3b1d5be009db88a303a92fca131e993e6ec7a6a4251722fa7f6831a4ff.
3489 ordinary rows preserved, 3490 total, signed=true, published=false.
Port revision 6302d6ab76848111b40352672a1530a6511d5eee944dfb920b7d56c45d68d9ce.
Native gc-id gc-ad2a618c077dfc0c78e4b189167d1b50 and
local np-ef033478f04ee2656decc40cd2d52a50 match the E2 formula.
No new payload or inventory hash computation, no signing key transfer.

## Contract confirmation and implementation

* E2 request schema is adopted in the existing gaming-mixed/1 endpoint:
  separately negotiated native-tree/1; exactly four native identity fields;
  all seven reservation operations and exact boot/session/reservation,
  library, generation, system, game identity. Deterministic game ID checked.
  JSON Schema is in docs/gaming-native/native-request.schema.json.
  Unknown or malformed fields are rejected, including a fake gc identity.
* No capability grant: well-formed requests are explicitly BLOCKED with
  NATIVE_CAPABILITY_UNAVAILABLE; native operations echo exact identity.
  No reservation/session/projection state is written by these requests.
  This is a staged wire contract, not implementation of successful transitions.
* G7 Store authenticates the native sidecar and the ordinary resolver against
  the same complete signed navigation index and persists them in the existing
  view/floor/pending transaction. Missing/mismatched/tampered sidecar fails
  before activation. Recovery authenticates all parts together; ordinary
  revision 16 behavior remains unchanged. Snapshot cache covers the same view
  inode. G2 sidecar API reads embedded envelope for revision 17 and retains
  previous optional-cache behavior for revision 16.
* Legacy mixed views omit native rows, never invent a ROM path or allow
  native selection through direct-content or download/1. Standard navigation
  view remains the full authenticated index. Inventory export uses only ROM
  paths. The old device publisher is fenced on any native catalogue to avoid
  silent removal. Ubuntu legacy editorial tooling still rejects the native
  revision; no automatic active workspace migration.
* VerifiedTree now has separate metadata and read guards for the future
  reservation owner. Metadata while OFFERED can use authenticated immutable
  layout without opening payload. Native projection reports statfs from
  signed sizes, zero free space; metadata operations call the fence.
  Pre-attach read denial exposes no bytes. Existing bounded whole-file
  verification, anonymous cache, zero-length handling and sticky fault remain.
  These adapter hooks have no live reservation caller in this commit.

## Remaining joint gates (not implemented or qualified)

- Native-tree/1 grant, native view pin compatible with E2, PREPARING /
  PREPARED / OFFERED / RUNNING exact responses, lease renewal, worker lifetime,
  attach process/cgroup proof and mount ID/alias/submount checks, terminal
  receipt / historical reconcile integration using the existing mixed GAME
  and VIEW journals. No new daemon or secondary owner is introduced.
- Actual FUSE worker on NG with dedicated bounded cache outside DVR, watchdog,
  correct pre-attach metadata and on-demand reads, cancellation while a
  remote read is stalled, recovery on backend or network failure.
- Native E2 frontend/launcher and combined fixtures; real USB/local priority
  and saves remain EmuELEC responsibilities. NE remains unqualified.
- USB downloads and signed block map deferred. No production publication
  until upgraded consumers and physical validation. Older Cloud builds are
  **not** compatible with revision 17 persisted view; rolling back code after
  activation requires a separate approved recovery plan.

## Test evidence

Targeted lab: 192 tests executed, 190 passed, 2 skipped, no failures or errors.
Native catalogue/activation/adapter (35), navigation (14), direct policy (17),
ordinary downloads (47), IPC (18), media (12), inventory (8), snapshot (7),
mixed (8), historical (12), backend catalog (3), R31 priority (10), standalone
projection (1). Both FUSE tests skipped because of missing lab dependencies/device. E2 tests were not run here. The real G6
signature is separately evidenced by Ubuntu's successful output. The new
offline activation probe uses the pinned real candidate and public key only,
writes a disposable profile and deliberately skips image synchronization.
Use it on Ubuntu before any installation. This is not a physical FUSE test.

```bash
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests"
export PYTHONDONTWRITEBYTECODE=1
export NATIVE_INVENTORY="$HOME/Downloads/smg-inventory.json"
python3 -m unittest discover -s tests -p 'test_r26_native*.py' -v
python3 tools/gaming_native_activation_probe.py \
  --dist "$HOME/GitHub/cloud.masqelec" \
  --public-key "$HOME/.config/masqelec/gaming-producer/navigation-public.pem"
```

Cloud ACK: E2 identity, signed catalogue and request contract accepted.
**HOLD** for all launch/download capabilities and installation. This is not
a claim that remote SMG works; G8 must implement and qualify reserve/attach/
release/history over the real existing backend before asking for a pilot.
