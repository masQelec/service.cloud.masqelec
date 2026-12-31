# R01-K1 — verified volume lifecycle foundation (HOLD)

Parent: 4398193a11be29b53e18885f4c1f22d5dd59ce41.
J8-B Ubuntu operator PASS: 42 targeted tests, 512 MiB warm verified in
1.83 s, 576 MiB verified after adaptive window, 631230464 bytes persistent
prefix, no residual lease or mount, permanent GamingCloud active.

## Implementation
- Extract authenticated descriptor admission and the verified LOOP/DM/SquashFS
  lifecycle into lib/gaming_squashfs_volume.py; the existing Ubuntu
  command exercises the same implementation. No additional content cache.
- Validate port and descriptor signatures, target, private operator-selected
  roots, image geometry, RO remote mount and exclusive durable reservation
  before creating devices. Session/generation authorization remains the
  responsibility of the existing native owner, not the volume helper.
- Exact read-only mapper/table and mount proof, pinned block descriptor,
  mount identity/nested-mount checks, shared mountinfo sample per read guard.
- On exit close descriptor, prove own mount identity, unmount, prove DM
  table, close mapper, prove and detach own hash loop, independently prove
  absence before deleting work and releasing the lease. Failure retains
  recovery evidence; no force or lazy unmount.
- Seven new tests, 49 targeted tests PASS in development environment.
  There has been no privileged kernel test of the extracted module yet.

## Ubuntu regression
Run the following to exercise the refactored shared code against the existing
signed J8-B descriptor and warm cache. No need to regenerate the signed object.
This does not modify the permanent GamingCloud service or catalogue.

```bash
(
set -euo pipefail
cd "$HOME/GitHub/service.cloud.masqelec"
git pull --ff-only origin 21
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_volume test_gaming_squashfs_adaptive test_gaming_squashfs_verity test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance
WORK="$HOME/squashfs-r01-j4.dpP2lm"
test -d "$WORK/cache"
test -d "$WORK/remote"
if mountpoint -q "$WORK/remote"; then echo LAB_ALREADY_MOUNTED; exit 1; fi
# Use the most recently modified existing J8-B descriptor, authenticated below.
DESCRIPTOR="$(find "$WORK" -maxdepth 2 -name descriptor.json -path '*/j8b.*/descriptor.json' -printf '%T@ %p\n' | sort -nr | head -n1 | cut -d' ' -f2-)"
test -f "$DESCRIPTOR"
RUN="$(mktemp -d "$WORK/k1.XXXXXX")"
sudo -v
systemctl is-active gaming-cloud.service
rclone mount users_gaming_1: "$WORK/remote" --config "$HOME/.config/rclone/account3.conf" --read-only --allow-other --cache-dir "$WORK/cache" --vfs-cache-mode full --vfs-cache-max-size 6G --vfs-cache-min-free-space 4G --vfs-cache-max-age 720h --vfs-cache-poll-interval 10s --vfs-read-chunk-size 4M --vfs-read-chunk-streams 4 --vfs-read-ahead 16M --buffer-size 8M --log-file "$RUN/rclone.log" --log-level INFO &
PID=$!
cleanup() {
  if mountpoint -q "$WORK/remote"; then
    fusermount3 -u "$WORK/remote" || { echo LAB_MOUNT_RETAINED; return 1; }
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
sudo env PYTHONPATH="$PYTHONPATH" /usr/bin/python3 tools/gaming_squashfs_verity_lab.py --descriptor "$DESCRIPTOR" --native-manifest "$HOME/squashfs-r01-ghi.cgs6h7/native/smg.signed.json" --public "$HOME/.config/masqelec/gaming-producer/navigation-public.pem" --tree "$HOME/squashfs-r01-verity.10p5OF/galaxy.verity" --remote-root "$WORK/remote" --cache-root "$WORK/cache" --phase preload | tee "$RUN/preload.log"
grep -q '^PRELOAD_READY=PASS$' "$RUN/preload.log"
grep -q '^LAB_CLEANUP=PASS$' "$RUN/preload.log"
grep -q '^RESERVATION_RELEASED=PASS$' "$RUN/preload.log"
sleep 25
sudo test ! -e "$WORK/cache/.masqelec-reservation/lease-v1"
sudo du -sh "$WORK/cache"
cleanup
trap - EXIT
! mountpoint -q "$WORK/remote" || exit 1
systemctl is-active gaming-cloud.service
echo "R01_K1_UBUNTU=PASS"
echo "LOG=$RUN/preload.log"
)
```

## Next integration
Existing NativeOwner/arcade worker already supports asynchronous PREPARING,
session fence, prepare deadline and cancellation. SystemProjection,
descriptor_from_mountinfo and native attach proofs currently require FUSE.
Do not start a parallel worker or advertise SquashFS by weakening those
checks. Implement a versioned transport-specific proof and bind the signed
descriptor/profile to the existing native catalogue generation, before
hooking the volume lifecycle into that worker. Negotiation, IPC progress,
real multimedia observation, historical cleanup across namespaces and
device runtime capability remain unresolved. K2–K6 and production HOLD.

## Operator result — 2027-01-01
K1 Ubuntu PASS: 49 tests, 512 MiB warm verified in 1.52 s, cleanup and
reservation release PASS, 604 MiB persistent cache, permanent GamingCloud
active. This qualifies the Ubuntu lab lifecycle, not MASTER/NE or full IPC.
