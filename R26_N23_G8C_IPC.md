# R26-N23-G8C — explicit native view and reusable draft (candidate, HOLD)

Base Cloud G8B: 2a3e2d4442a346022c86df3fa04ebdb3e4ebfa4e.
Read E2 ACK at EmuELEC 84f808d9e50a3f06239ffcc77dca3d7f9c8b4a3b.
E3-A1 ACK supplied by operator: source-neutral identity, external saves, USB
priority, no live ES delta yet. Accepted those boundaries. No assumption of
physical qualification, new runtime or additional save owner. No change to
EmuELEC, firmware, devices, production, distribution or signing keys.

## Wire proposal for EmuELEC review

Keep E2's seven reservation operations and its separate stateless
capabilities grant with exact native_limits. No new transport operation,
socket, backend or journal. **The production dispatcher still returns
NATIVE_CAPABILITY_UNAVAILABLE; gaming-native-catalog/1 remains launch=false,
download=false.** The candidate handler is injected only in the laboratory
fixture. The public daemon never constructs it; no runtime configuration
or environment flag enables it.

1. Existing transport/1 capabilities handshake.
2. Existing ROM extended open, e.g. direct-content/1 or arcade-cache/1.
   Keep the existing pin, generation, expiry, policies and ROM rows.
3. Separately ask for E2 native-tree/1 capabilities.
4. Explicit native view on the same session, only after step 2:

```json
{"version":"gaming-mixed/1","operation":"view","extensions":["native-tree/1"],"boot":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","session":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}
```

Candidate response has version, result OK, extensions, boot, session, library,
generation, platforms, digest, expires_at and storage. The native row is
authenticated against the same navigation generation; includes E2 metadata,
images, format native, strategy REMOTE_READ, romset null, content_set false,
availability UNVERIFIED. Existing ROM view requests still omit the native
row. No open operation with native-tree/1 alone; no automatic pin upgrade.

The candidate stores native_selection (the E2 four-field identity) and
native_digest in the existing VIEW journal, without changing ordinary pin
fields. A native prepare cannot proceed without this selection in the pin,
and the actual signed envelope is checked again by the async worker. No
new selection can replace one already pinned. An active reservation bars
adding a new binding. A separate normal view remains unchanged. Exact
identity is echoed on valid blocked reservation requests, including
BOOT_MISMATCH. The lab can still query/release a reservation if new prepare
is unavailable. Terminal acknowledgement requires existing absence proof.
No claim of a finalized mutual contract until EmuELEC accepts step 4.

## Common resource model

The unsigned draft producer derives immutable revision/data bytes from
canonical inventory entries and remote slug rather than Galaxy constants.
Common structure and VerifiedTree no longer require a Galaxy .prepared
marker; the existing SMG signing/verification allowlist still does.
The existing fixed two resource roots gamedata and embedded are the v1
projection ABI. Generic draft example input has port_id, title, variant,
remote_slug, engine (name, abi, adapter, sha256), runtime_targets and
entries. The command:

```sh
python3 tools/gaming_native_prepare.py --draft-spec spec.json --output NEW_DIRECTORY
```

writes native-draft.json and report.json, neither signed nor published.
It refuses a signing key. Existing --inventory and accredited SMG output
names remain. A second synthetic engine/data tree without .prepared passed
common structure, deterministic revision and verified random read. No
claim that another real port is playable. The v1 signed catalogue is still
single-port and pinned to SMG, including index/sidecar location and engine
allowlist. Future joint schema and producer UI must handle multi-port
publication and register engines exclusively in the consumer; do not
relax the current signer or accept untrusted commands to achieve that.

## Qualification

Framed socketpair test uses real transport/1 dispatcher, signature on a
fixture navigation generation using a synthetic Ed25519 key, real shared
VIEW/GAME files and real async worker. Ordinary open, stateless grant,
explicit native view, wrong boot/identity, missing view, prepare/status,
handoff, attach, release and terminal replay tested. Projection, systemd
and game namespace proofs are simulated; no physical FUSE test claimed.
Existing R30 gates remain; E3-A1 external save owner and UI admission
remain EmuELEC responsibilities. The native catalogue/download public
grants remain absent.

On isolated Ubuntu (not MASTER), reuse the existing NATIVE_INVENTORY file,
check SHA-256, run the regression groups below. For physical Ubuntu FUSE
run only if /dev/fuse is accessible and pyfuse3/trio are present in the
test interpreter; both tests mount only private temporary fixture trees.
Do not install a daemon or change real mounts. Physical NG qualification
still requires real namespace binds, attach/launcher evidence, bounded
worker shutdown, recovery, cache partition and DVR load measurements.
NE remains separate. Native tree download stays HOLD.

```sh
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests"
export PYTHONDONTWRITEBYTECODE=1
export NATIVE_INVENTORY="$HOME/Downloads/smg-inventory.json"
for pattern in 'test_r26_native*.py' 'test_gaming_arcade*.py' 'test_gaming_mixed.py' \
 'test_gaming_ipc*.py' 'test_gaming_download*.py' 'test_gaming_direct_policy.py' \
 'test_gaming_prepare_direct.py' 'test_gaming_historical_recovery.py' \
 'test_gaming_projection.py' 'test_backend_catalog.py' 'test_r31_library_priority.py'; do
  python3 -m unittest discover -s tests -p "$pattern" -q || exit 1
done
```

## Observed regression result

57 native tests (56 PASS, 1 FUSE skip); arcade 19, mixed 8, IPC 18,
download 47, direct policy 17, prepare direct 11, historical 12, projection
1 skipped, backend catalogue 3, R31 library priority 10. Total 203
distinct tests, 201 PASS, 2 skipped, zero failures/errors. The final
native run included the real accredited inventory SHA256
3fc50e81c9ca4e02c8ec6347cb2b6884eddb1d4dc1320ca5fb112334dcad4ed3
without re-inventorying or accessing payloads. /dev/fuse and pyfuse3 were
absent from the development environment. The two skips are not a physical
success. No catalogue revision or publication changed.
