# GamingCloud direct-content/1 — Cloud 2.3.43 RC5

Opt-in extension of gaming-mixed/1. No transport change: same Unix socket,
root peer authentication, framing, operations, CONTROL/BULK lanes, session
and reservation lifecycle. No new daemon, mount, writer or emulator process.
Old consumers omit extensions and receive exactly the old row and offer
shapes. Dependency-bearing games are not admitted by legacy clients.

## Negotiation and launch

Request (inside the existing IPC envelope):
`{"version":"gaming-mixed/1","operation":"capabilities","extensions":["direct-content/1"]}`.

Response:
```json
{"version":"gaming-mixed/1","result":"OK","gaming":1,"capabilities":["gaming-mixed/1"],"preparation":["REMOTE_READ"],"extensions":["direct-content/1"],"limits":{"resources":32,"technical_bytes":33554432,"descriptor_bytes":262144}}
```

Only negotiate when the response echoes the extension. Send the same
`extensions:["direct-content/1"]` on OPEN and VIEW with the usual boot and
session fields, not on PREPARE/HANDOFF or other operations.
The opened view pins the authenticated navigation generation and the private
policy revision/digest; switching extensions or changing authority within a
session blocks the request. Reopen in a new admitted session.

OPEN/VIEW retain the existing view digest over library, generation and
platforms. Each negotiated row adds `format` (lowercase extension),
`romset` (string or null), `content_set` (boolean). A blocked row retains
strategy null and availability PREPARATION_UNSUPPORTED. An eligible row
uses REMOTE_READ/UNVERIFIED; actual availability is proved at PREPARE.
No BIOS paths, checksums or dependencies appear in public navigation or VIEW.
A physical engine must still support the format and the specific ROMset.

PREPARE uses the same library/generation/system/game/reservation fields.
For ordinary single files it returns existing RC4 shape. For a signed
closure it additionally returns `content_set:true` and
`content_digest` (64 lowercase hex characters); bytes is primary file size.
STATUS/ATTACH retain these fields. HANDOFF returns the ordinary OFFERED
fields plus the same content_set/content_digest and:
```json
{
  "mode": "DIRECT_CONTENT",
  "source": "/storage/emulators/roms/mame2010/example.zip",
  "entrypoint": "roms/mame2010/example.zip",
  "romset": "mame2010",
  "files": [
    {"path":"roms/mame2010/example.zip","kind":"primary","bytes":1234,"revision":"<64 hex>","sha256":null,"strategy":"REMOTE_READ"},
    {"path":"roms/mame2010/parent.zip","kind":"parent","bytes":5678,"revision":"<64 hex>","sha256":null,"strategy":"REMOTE_READ"}
  ]
}
```
Example only; real checksums are 64 lowercase hex. Each resource is relative
to the existing /storage/emulators mount; source must equal mount + entrypoint.
First file is the primary. Kinds: primary, parent, arcade_bios, chd, track,
bios. Only bios uses LOCAL_TECHNICAL; it has mandatory SHA-256. A CUE/GDI
primary also carries SHA-256. Other resources have null SHA-256; their
signed resource revision is SHA-256 of canonical JSON
`[path, size_bytes, mtime_ns]` (sorted keys, compact UTF-8, newline), as RC4.
The opaque content_digest binds the complete signed entry and observed
file identities; the consumer compares it across PREPARE/HANDOFF/ATTACH,
not recomputes it.

Consumer must verify exact selection, digest, locally supported ROMset,
size limits and RO FUSE mount identity; only expose declared resources to
the core. Preserve relative layout for arcade parent/CHD and descriptor
tracks. Copy only authorized private BIOS to a private per-session local
technical directory, checking SHA-256 and size; never overwrite user BIOS
or copy full ROMs as a general requirement. Verify descriptor SHA-256 and
references again before passing it to a core. No save/config writes under
the remote mount. Never fall back to arbitrary paths or another ROMset.
The existing CANCEL/RELEASE/RECONCILE protocol remains authoritative.
A missing dependency, changed revision, unauthorized path, expired/pinned
policy or mount change blocks; unexpected errors retain normal IPC error
and reconciliation semantics. No independent RESOLVE is required.

## Admission

Single-file allowlist: nes/nes; snes/sfc,smc; gb/gb; gbc/gbc; gba/gba;
megadrive or genesis/md,gen,smd,bin; mastersystem or sms/sms; gamegear/gg;
psx/chd; sega32x/32x,bin; n64/n64,z64,v64; nds/nds; psp/iso,cso.
These are storage-level eligibility, not assertions about core compatibility.
Everything else remains in navigation but not automatically launchable.

Private closures:
- mame/mame2003/mame2003plus ZIP: mame2003-plus only;
  mame2010 ZIP: mame2010 only; arcade/fbneo/fba/neogeo ZIP: fbneo only.
  Parent and arcade BIOS ZIPs must share the primary directory; CHDs must
  be within that directory tree. Trust the producer's reviewed ROMset
  declaration; no inference of parent/BIOS/CHD from names or ZIP contents.
- dreamcast CHD/GDI/CUE; segacd and megacd CHD/CUE; psx CHD/CUE/GDI/ISO/PBP;
  pcenginecd and saturn CHD/CUE. Dreamcast, Sega CD, PC Engine CD and Saturn
  require explicitly authorized BIOS. Consumer still must have compatible core.
- FDS under nes/fds/famicom requires authorized BIOS. Single-file
  platforms may have optional explicit technical BIOS closures.
- Naomi/Atomiswave, M3U multidisc, other executable content/ports remain
  blocked; no engine support/ROMset claims beyond the above.

NG backend remains qualified as before. NE binary/core availability does
not activate Cloud's unqualified NE runtime. Physical CLIENT and NE
qualification are separate from this contract.

## Private producer policy, signing and delivery

The producer supplies a reviewed inventory of exact closure declarations.
No BIOS, ROM or private manifest goes in a public GitHub ZIP. Policy is
an envelope with exactly `body` and base64 Ed25519 `signature`.
Body: `schema:"direct-content/1", library:<navigation library UUID>,
revision:<monotonically increasing positive integer>, games:{gc-id:entry}`.
Entry: exactly system, romset (null for non-arcade), files (1..32).
Each file has exactly path, kind, bytes, revision, sha256 as above (without
strategy). Signature input: ASCII domain
`masqelec-gaming-direct-content-v1` then NUL then ASCII lowercase SHA-256
of canonical JSON body. Existing trusted navigation Ed25519 key only.
Maximum envelope 4 MiB. Empty games at higher revision explicitly revokes
all grants. Conflicting or lower revisions rejected; local floor retained.

Producer helper (use repository PYTHONPATH; spec/body/key files mode 0600,
output in a private directory):
```sh
export PYTHONPATH="$PWD/service.cloud.masqelec"
python3 -m lib.gaming_direct_policy build --root /home/ubuntu/GamingCloud \
  --spec /private/closure-spec.json --revision 1 --output /private/body.json
python3 -m lib.gaming_direct_policy sign --body /private/body.json \
  --key /private/navigation-signing.pem --output /private/signed.json
```
Sign on the trusted signing host; never export the signing key to a client.
Spec is a list of {system,romset,primary,dependencies:[{path,kind}]}.
CUE/GDI tracks are derived by strict bounded parser; optional tracks are
not guessed. Arcades require an explicit audited dependency list, including
an empty list only for an explicitly reviewed self-contained set. The tool
does not determine ROMset/core compatibility from filenames. It stats game
resources, reads only descriptors <=256 KiB and BIOS <=32 MiB total per game.
Verify that producer and client report identical revision timestamps (as RC4).
Copy the completed signed envelope **from Ubuntu producer only** to
`/home/ubuntu/GamingCloud/bios/.masqelec-direct-content-v1.json` using an
atomic replacement in that directory. Never write the mount from NG/NE.
The backend retrieves only this fixed private file during existing normal
catalogue maintenance (300s, first eligible boot cycle); validates signature,
schema, revision and atomic local activation. Cache is keyed by local policy,
floor and authority key identities. Invalid or missing policy disables
advanced grants when observed; revocation is eventual (rclone directory
cache and maintenance interval), not immediate. The public signed navigation
generation and its immutable objects are unchanged. Metadata-only editorial
changes do not require re-signing a closure if its primary revision matches.
A policy matching a stale primary is not admitted. No per-launch whole-catalogue
traversal or internet query occurs. Only selected resources are checked with
RC4 O_PATH traversal and fresh RO mount receipts before/after. BIOS/descriptors
are hashed in PREPARE; HANDOFF rechecks all identities, and the consumer must
verify technical bytes before use.

Synthetic positive/negative fixtures: tests/test_gaming_direct_policy.py.
No copyrighted game/BIOS assets included. Physical launch testing remains
required; publishing actual reviewed private closures is not done by this commit.
