# GM-R08-A/B/C/D — automatic port profile workflow (lab)

Base GM-R07-P5/P6/P7 8bbfdf9faa13d8977e9b5c208178e65f4101842b.
Concurrent Cloud O12-D c1f2da1b8f6193f9c90bfc2647f8339459bc934c preserved;
its authenticated unverified-tail semantics and interop tests are reused. No
production activation, signing, key provisioning, catalogue update, image
construction/upload, mount operation or service changes.

## A — desktop and persistent queue

The native tab has three new actions: analyze a prepared local bundle, process
the authenticated evidence inbox and optimize, and verify existing Galaxy.
All use the existing private queue, with strict fixed command grammar and
canonical request snapshot plus SHA256. No credentials in jobs or reports
(only a local credential file path). Result review is read-only and never
calls workspace activation. Profile generation uses P2/P3 and P4 from
the selected native draft and existing build bundle (not a new build).
The user sets nominal link Mbps (100 default); conservative FULL remains
the generated descriptor; progressive experiments and simulations are
separate. Target availability comes from the actual port. No implicit
physical qualification. This is not yet a generic automatic resource
import/build trigger or an unattended remote poller.

## B — draft contract for Cloud coordination (not frozen)

Current V1 navigation authenticates the native sidecar, not the general
SquashFS V2 envelope selection. R08 reuses the actual signed catalogue
and native manifest validation and existing signed descriptor verifier.
An independently approved full SHA256 of the current descriptor is still
required. Do not select a descriptor using an evidence report.

Proposed binding (Manager-only draft, not used by consumers):
`gaming-native-squashfs-binding-proposal/1`. Exact catalogue generation,
game ID, native signed envelope SHA256, native port body digest, port/variant,
resource revision, engine identity, exact signed descriptor SHA256, immutable
suggested GitHub path `gaming/squashfs/v2/<descriptor-sha256>.json`,
image bytes/hash, verity root/tree SHA256, profile revision and target set.
Canonical JSON and proposed separate Ed25519 domain:
`masqelec-gaming-native-squashfs-binding-proposal-v1\\0` followed by lowercase
ASCII SHA256 of the canonical body. Existing descriptor, native and navigation
domains and keys are unchanged. Prototype verifier accepts only the exact
body derived from already authenticated source objects and independently
authenticated envelope digest; no signing implementation or activation.

Cloud must agree the final name/domain/path and authenticated catalogue
pointer (generation, game ID, profile revision, binding envelope SHA256),
with monotonic profile revision and authenticated rollback policy. The pointer
cannot be inferred from GitHub names or HMAC evidence. The binding object
must NOT commit to the Git commit containing itself; the review plan instead
records the expected parent for the future Git transaction. Profile-only
changes retain image/verity/resource identity and require a new signed
descriptor and binding only after explicit authorization. Existing
`gaming_manager_publish.py` allowance is unchanged; rev18 remains HOLD.
No producer of a signed pointer exists in this phase.

## C — persistent batch cycle

Operator selects a mode-0600 canonical JSON config (no newline) with absolute
canonical local paths, **no secrets embedded**:

    {"dist":"/.../cloud.masqelec","public_key":"/.../navigation-public.pem","context":"/.../context.json","descriptor":"/.../signed-v2.json","inbox":"/.../inbox","credentials":"/.../existing-lab-credentials.json","pins":"/.../trusted-pins.json"}

Context and pins are snapshotted by digest. Context fields and credentials
format are documented in GM_R07_P567.md. Credentials must already exist
outside GitHub, GamingCloud, source repo and job state. Directory inbox
must be 0700, complete exports mode 0600 named evidence-<id>.json.
No credentials provisioning, transfer, deletion or consumption of pending files.
The worker processes the bounded complete inbox in deterministic filename order,
verifies actual HMAC and filename, keeps original evidence in isolated SQLite
`<state>/port-profile-lab-v1/runtime-evidence-v1.sqlite3`, then calls the P6/P7
optimizer once. Duplicate replay is harmless; invalid/conflicting inputs hold
the review without deleting evidence; valid preceding imports remain durable
and retry is safe. Old trusted pins and keys must be retained for historical
re-verification. Only clean matching B2 observations may change remaining
background order; no promotion from absence of evidence and no homologation.
The cycle is triggered by the user through the existing queue; no new
daemon, timer, remote transport or production key. Interrupted tasks can be
resubmitted with identical inputs; no automatic replay of interrupted queue
jobs. NG/NE remain independent.

## D — existing Galaxy, no reconstruction

Identity fences: gc-ad2a618c077dfc0c78e4b189167d1b50, super-mario-galaxy,
RMGE01-r0-s1, resource revision 6302d6ab76848111b40352672a1530a6511d5eee944dfb920b7d56c45d68d9ce,
image SHA256 ce2fc8c7b5a4daf7b3f6b7d169f991ae929fcfc6b21e2a1b194be92da0671f41,
3385466880 bytes, 808 blocks, NG profile. The existing catalogue/descriptor
signature and exact native/game linkage are checked. Image and tree are opened
read-only and checked against signed block and full SHA256, then veritysetup
verify runs with authenticated format, root and salt on the same inherited
open fds. File identity is rechecked. No loop, mapper, mount, extraction,
build or transfer. This tests local integrity, not cold-cache performance or
physical execution.

The actual Ubuntu image is known at
`/home/ubuntu/GitHub/masqelec-squashfs-lab/r01-a-20261231-125108/galaxy.squashfs`.
The accredited tree path, existing signed descriptor path and independently
approved descriptor envelope SHA256 must be supplied by the operator/Cloud.
Do not invent these values or recompute the expected pin from the file.
The read-only configuration helper copies only the small authenticated
descriptor and derived context to a new private audit folder. Example
(using independently supplied SHELL variables DESCRIPTOR, DESCRIPTOR_SHA, TREE):

    PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec" \
      python3 "$CANDIDATE/tools/gm_r08_galaxy_config.py" \
        --dist "$HOME/GitHub/cloud.masqelec" \
        --ref 2ffc6bdac44635ff136fa0f0cb7115329371d84c \
        --public-key "$HOME/.config/masqelec/gaming-producer/navigation-public.pem" \
        --descriptor "$DESCRIPTOR" --expected-descriptor-sha256 "$DESCRIPTOR_SHA" \
        --image "$HOME/GitHub/masqelec-squashfs-lab/r01-a-20261231-125108/galaxy.squashfs" \
        --tree "$TREE" --output "$AUDIT/galaxy"

Pass "$AUDIT/galaxy/galaxy-config.json" as third argument to
gm_r08_validate.sh, or select it in the new GUI action once installed.
Without those inputs, report GM_R08_D_GALAXY_LOCAL_INTEGRITY=HOLD_INPUTS.
No physical calibration is implied by a local integrity PASS.

## Validation

Targeted source tests: 51 run, 49 passed, 2 skipped (X11 display and
external planner fixture), zero errors. Includes 12 R08 tests, P5-P7 and
Cloud O12-D interop tests, legacy desktop/editorial regressions. Local environment lacks actual SquashFS/verity binaries and GUI
display; the Ubuntu script reuses the prior successful P567 synthetic bundle
and performs two real queued profile calculations and a real read-only
verity check, without rebuilding even the synthetic image. It optionally
checks existing Galaxy with the above configuration. No installation or
service restart; the candidate stays in detached worktree until homologation.

## Cloud O13 acknowledgement (source candidate)

See R01_O13.md. Shared detached pointer contract retains the original
binding schema/domain without circular catalog hashes. Existing signed
descriptor remains the parent of the unsigned review. O13 receiver imports
authenticated reports directly into the same private P5 ledger; normal R08
cycle reviews it even with an empty local inbox. Real transport activation,
Galaxy independent descriptor pin/local integrity, pointer acceptance and
physical calibration remain HOLD. No publication or image rebuild.
