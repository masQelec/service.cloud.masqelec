# R01-J4–J7 — authenticated verity and preload laboratory

Base: ee29c27decbc0b8d34d9ba2f4b185a538d6c5454.
No modification of active catalogue rev17, Gaming Manager, EmuELEC, firmware,
Tvheadend, production services or existing storage mounts.

## Evidence supplied by operator
Ubuntu J2: local dm-verity full image hash passed, 2,376 files, corruption
rejected. J3-A: isolated rclone 1.76.1 VFS full, remote verity open 9.274 s,
mount 0.011 s, inventory 0.027 s, 16 random 128 KiB reads mean 2.563 s,
median 2.540 s, maximum 4.083 s; sparse allocation approximately 371 MiB.
Permanent GamingCloud service preserved. Physical NG/NE not yet qualified.

## Implemented
- J4: gaming-squashfs/2, separate signature domain, strict verity geometry,
  SHA256 root, salt and technical tree digest/size bound to existing signed
  port and image. Producer checks image and tree then runs veritysetup verify
  with explicit parameters (no reliance on mutable superblock). Existing /1
  remains valid. Legacy full-image cache rejects /2 to avoid duplicate data.
- J5: explicit Ubuntu-only experimental CLI, local authenticated tree staged
  under /run, unique read-only dm mapping, complete table and loop backing
  proof, private RO squashfs mount, strict reverse cleanup on normal exit.
  The data image stays in rclone VFS. No force or lazy unmount.
- J6: conservative whole-image space admission plus free-space floor,
  independent of speculative progress, no eviction of active data. Lab
  caller must supply the actual dedicated VFS cache filesystem; no durable
  production lease or multi-game quota manager yet.
- J7: signed priority ranges then sequential initial target, bounded
  single-reader prefetch through the verified block device, exact logical
  progress, optional throttled remainder and cooperative cancellation.
  Kernel-blocked reads cannot be guaranteed immediately cancellable.
  No game runs during the CLI; runtime prioritization/adaptive pause,
  warm coverage receipts, boot recovery and IPC still need integration.

The selected 512 MiB threshold and 4 MiB/s are **experimental**, not tuned
or homologated. dm-verity verifies blocks as read; no whole-image rehash
on device at launch. A VFS allocation is not verified coverage. Do not copy
or edit rclone sparse files directly. The signed tree is a separate technical
artifact; distribution location and lifecycle remain to be coordinated.
No new capabilities on transport/1 yet; existing IPC remains unchanged.

## Ubuntu test (operator; no MASTER required)
Run after pulling this source commit. Uses supplied J1 assets. The private
signing key never leaves Ubuntu. No remote writes. Keep the existing RW
GamingCloud service running; the additional mount is isolated and RO.

```bash
(
set -euo pipefail
cd "$HOME/GitHub/service.cloud.masqelec"
git pull --ff-only origin 21
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_verity test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance
umask 077
WORK="$(mktemp -d "$HOME/squashfs-r01-j4.XXXXXX")"
HASH=ce2fc8c7b5a4daf7b3f6b7d169f991ae929fcfc6b21e2a1b194be92da0671f41
IMAGE="$HOME/GitHub/masqelec-squashfs-lab/r01-a-20261231-125108/galaxy.squashfs"
TREE="$HOME/squashfs-r01-verity.10p5OF/galaxy.verity"
MANIFEST="$HOME/squashfs-r01-ghi.cgs6h7/native/smg.signed.json"
PUBLIC="$HOME/.config/masqelec/gaming-producer/navigation-public.pem"
PRIVATE="$HOME/.local/share/masqelec/gamingcloud/keys/navigation-signing.pem"
ROOT=5e0289d39aad075f30270cb4e23291946f76cdd299c7d79c1ecf5c5ed247ce10
SALT=7169457ee398e7fcabb166a920da26d68754ff9580e0486405672b790b545d5f
TREEHASH=f078c07e8d6250539f554851b8dc6dd502bd1391a0aa38fceb6bd442ae61a4c1
cat > "$WORK/profile.json" <<'JSON'
{"Amlogic-ng.arm":{"strategy":"PRELOAD_PROGRESSIVE","preload_bytes":536870912,"priority_blocks":[],"background_bytes_s":4194304,"read_ahead_mib":16,"read_chunk_mib":4,"read_streams":4,"adaptive":false,"validated":false}}
JSON
python3 tools/gaming_squashfs_prepare.py --image "$IMAGE" --native-manifest "$MANIFEST" --public "$PUBLIC" --private "$PRIVATE" --profile "$WORK/profile.json" --remote "ports/.masqelec-squashfs-lab/smg/$HASH/galaxy.squashfs" --expected-sha256 "$HASH" --output "$WORK/squashfs-v2.signed.json" --verity-tree "$TREE" --verity-root "$ROOT" --verity-salt "$SALT" --verity-tree-sha256 "$TREEHASH"
mkdir "$WORK/remote" "$WORK/cache"
rclone mount users_gaming_1: "$WORK/remote" --config "$HOME/.config/rclone/account3.conf" --read-only --allow-other --cache-dir "$WORK/cache" --vfs-cache-mode full --vfs-cache-max-size 6G --vfs-cache-min-free-space 4G --vfs-read-chunk-size 4M --vfs-read-chunk-streams 4 --vfs-read-ahead 16M --buffer-size 8M --log-file "$WORK/rclone.log" --log-level INFO &
PID=$!
cleanup() {
  if mountpoint -q "$WORK/remote"; then
    if ! fusermount3 -u "$WORK/remote"; then
      echo "LAB_MOUNT_RETAINED=$WORK/remote"
      return 1
    fi
  fi
  if kill -0 "$PID" 2>/dev/null; then kill "$PID"; fi
  wait "$PID" 2>/dev/null || true
}
trap cleanup EXIT
for i in $(seq 1 30); do
  mountpoint -q "$WORK/remote" && break
  kill -0 "$PID"
  sleep 1
done
mountpoint -q "$WORK/remote"
sudo env PYTHONPATH="$PYTHONPATH" /usr/bin/python3 tools/gaming_squashfs_verity_lab.py --descriptor "$WORK/squashfs-v2.signed.json" --native-manifest "$MANIFEST" --public "$PUBLIC" --tree "$TREE" --remote-root "$WORK/remote" --cache-root "$WORK/cache" --phase preload | tee "$WORK/preload.log"
du -sh "$WORK/cache"
systemctl is-active gaming-cloud.service
echo "WORK=$WORK"
echo "R01_J4_J7_UBUNTU=PASS"
)
```

Expected: VERITY_PRODUCER=PASS, VERIFIED_SQUASHFS_MOUNT=PASS,
PRELOAD_READY=PASS, LAB_CLEANUP=PASS. The CLI logs a private mapping/work
identifier for manual recovery if cleanup fails. Do not force detach.
After this first test compare a repeated preload from the same isolated
cache and full prefetch in a separate measured window. No production release.

## Validation in development workspace
31 targeted tests PASS, including seven new tests with actual temporary
Ed25519 signatures, invalid geometry/tree/table rejection, legacy route
rejection, cancellation, range scheduling, storage admission and throttle.
No privileged device mount in this workspace; Ubuntu regression and physical
NG/NE remain pending.
