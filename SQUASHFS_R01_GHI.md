# SquashFS R01-G/H/I foundation — experimental, no activation
Base fa1d539d6112825e34b0a064cd1e519a84eeccf8 (R32).
EmuELEC ACK R32-FIX5: 1.0.52 b07fbb0f2b940c29abd09fca2d420342907fb22f.
Device powered off; Ubuntu accessible by operator. No production changes.

## Delivered
- Separate domain-signed gaming-squashfs/1 descriptor, pinned existing key,
  binding to the canonical authenticated native-port body digest. Image
  SHA256, exact bytes, fixed 4 MiB block digests, independently versioned
  manually approved profile per supported target. No new engine authority.
- Ubuntu descriptor generator consumes an existing signed native manifest,
  a locally verified SquashFS, explicit expected hash and operator profile.
  No publication, no private key transfer.
- Full-image cache adapter reuses GamingCache atomic downloads, SHA256,
  capacity/reserve and pin-based eviction; no second lease database.
  USB_REQUIRED on space admission failure. Consumer must supply existing
  trusted port, fenced direct fetch and proven session lifecycle.
- Read-only mount evidence: exact root squashfs, loop major/minor, backing
  file, flags, no nested mount. This is proof only, not a mount manager.
- Existing R32 IPC remains untouched. Not advertised or dispatched.

## Important limits
This is a foundation, not finished G/H/I/J. The baseline uses a single
content-addressed local complete image fetched directly (not via VFS full,
which would duplicate content); an eventual progressive implementation
must use one durable data cache, not both. Existing GamingCache rehashes
complete objects on reuse; optimization and durable identity receipts
remain open. Current cache download holds its transaction lock. No
progress or cancellation IPC; no worker/owner integration yet.
PRELOAD_PROGRESSIVE and STREAM_CACHED profiles are representable but
rejected by the adapter. A whole-image hash does not verify unread blocks
before exposing a remote loop; must solve this before enabling progressive.
Mount lifecycle, boot recovery, profile revision floor and generation-bound
publication still pending. No changes to native-tree/1, PACK, rclone, GM,
EmuELEC, Tvheadend, firmware, or active catalogue rev17.
Never mount unverified bytes. Do not mark the experimental profile validated.

## Ubuntu procedure (operator; local only)
From repository root, after fast-forward to the foundation commit:
```bash
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance
umask 077
LAB="$(mktemp -d "$HOME/squashfs-r01-ghi.XXXXXX")"
REV=6302d6ab76848111b40352672a1530a6511d5eee944dfb920b7d56c45d68d9ce
HASH=ce2fc8c7b5a4daf7b3f6b7d169f991ae929fcfc6b21e2a1b194be92da0671f41
IMAGE="$HOME/GitHub/masqelec-squashfs-lab/r01-a-20261231-125108/galaxy.squashfs"
PUBLIC="$HOME/.config/masqelec/gaming-producer/navigation-public.pem"
PRIVATE="$HOME/.local/share/masqelec/gamingcloud/keys/navigation-signing.pem"
echo "$HASH  $IMAGE" | sha256sum -c
python3 tools/gaming_native_prepare.py --inventory "$HOME/.config/masqelec/gaming-producer/inventories/smg-$REV.json" --output "$LAB/native" --public-key "$PUBLIC" --signing-key "$PRIVATE" --authorize-sign
cat > "$LAB/profile.json" <<'JSON'
{"Amlogic-ng.arm":{"strategy":"PRELOAD_FULL","preload_bytes":3385466880,"priority_blocks":[],"background_bytes_s":0,"read_ahead_mib":16,"read_chunk_mib":4,"read_streams":2,"adaptive":true,"validated":false}}
JSON
python3 tools/gaming_squashfs_prepare.py --image "$IMAGE" --native-manifest "$LAB/native/smg.signed.json" --public "$PUBLIC" --private "$PRIVATE" --profile "$LAB/profile.json" --remote "ports/.masqelec-squashfs-lab/smg/$HASH/galaxy.squashfs" --expected-sha256 "$HASH" --output "$LAB/squashfs.signed.json"
echo "LAB=$LAB"
sha256sum "$LAB/squashfs.signed.json"
```
The profile is explicitly a full-image test baseline, not a change to the
approved progressive goal. No remote data mutation or catalogue publication.
Lab: 24 tests passed (6 new including real ephemeral Ed25519 signatures,
profile tampering, image hash denial, warm cache across instances, space
admission, progressive HOLD and synthetic mount proof; 18 existing).
No actual mount attempted here; Linux physical and full regression pending.
