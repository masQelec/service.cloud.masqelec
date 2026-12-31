# R01-J8-B — adaptive verified prefetch (experimental)

Base: 4fd1f2408e434cc04df69e2f10fb54fc3b527c74.

## Ubuntu J8-A evidence (operator)
512 MiB verified initial range: cold 48.45 s, warm 1.72 s (28.2x faster).
These are preload times, not total launch times. VFS retained 540.5 MiB
of reported ranges after maintenance: [0,565174272) and
[3383885824,3385466880). Immediate close previously left Rs=null despite
allocated blocks. Wait for range metadata to persist before lab teardown;
never edit VFS metadata or directly consume sparse cache files. Logical
allocation is not cryptographic coverage: dm-verity remains the read path.

## J8-B
- Signed adaptive profile, one background reader, 4 MiB verified work units,
  capped logical read rate. Media active/unknown and foreground demand
  stop new speculative reads. Aggregate CPU >=75% or iowait >=10% reduces
  rate to one quarter; CPU >=90% or iowait >=20% pauses. No burst credit.
  These thresholds are experimental, not physically tuned.
- Durable exclusive lease in each dedicated VFS cache, before LOOP/DM
  creation. Authenticated descriptor digest, image, capacity, free-space
  floor, mapper and work identity recorded. Conservative full-image
  admission without subtracting sparse allocation; insufficient space
  returns USB_REQUIRED. Ranges remain solely in the rclone cache.
- Atomic journal using existing quiesce primitives. Interrupted reservations
  retire only after independent host mount/mapper/LOOP absence proof.
  Residual objects or invalid state block new work; no forced removal.
- Cooperative cancellation, per-read guards, bounded pause (120 s),
  predictable cleanup. A blocked kernel/FUSE read cannot be preempted;
  this is not guaranteed bandwidth/CPU isolation or kernel QoS.
- Existing multimedia activity decisions can feed the scheduler; tests
  exercise idle/recording/unknown. Ubuntu CLI uses explicitly simulated
  activity markers, not live TVH/Kodi arbitration. No global shared-cache
  quota, no daemon/IPC integration or physical runtime guarantee yet.
- 42 targeted tests passed in development workspace, including 11 new
  tests; Ubuntu privileged execution PASS (operator, 2027-01-01): 42 targeted tests, 512 MiB preload in 1.83 s, 576 MiB verified after adaptive window, persistent prefix 631230464 bytes, reservation released, laboratory unmounted, permanent service active. Full regression still pending.

Next: validate real pressure and persistent range reuse on Ubuntu.
Then integrate lifecycle and real activity observations into the existing
backend and session contracts with EmuELEC (K). No new IPC advertised.
NG/NE physical qualification, catalogue publication, addon distribution,
Gaming Manager and production remain HOLD.

## Ubuntu repeatable experiment
Reuses J8-A cache, creates only a new local signed descriptor and log.
Do not start if another laboratory instance uses this cache. Permanent
GamingCloud stays running. The activity controller is explicitly synthetic.

```bash
(
set -euo pipefail
cd "$HOME/GitHub/service.cloud.masqelec"
git pull --ff-only origin 21
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_adaptive test_gaming_squashfs_verity test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance
umask 077
WORK="$HOME/squashfs-r01-j4.dpP2lm"
test -d "$WORK/cache"
test -d "$WORK/remote"
! mountpoint -q "$WORK/remote" || { echo LAB_ALREADY_MOUNTED; exit 1; }
RUN="$(mktemp -d "$WORK/j8b.XXXXXX")"
HASH=ce2fc8c7b5a4daf7b3f6b7d169f991ae929fcfc6b21e2a1b194be92da0671f41
IMAGE="$HOME/GitHub/masqelec-squashfs-lab/r01-a-20261231-125108/galaxy.squashfs"
TREE="$HOME/squashfs-r01-verity.10p5OF/galaxy.verity"
MANIFEST="$HOME/squashfs-r01-ghi.cgs6h7/native/smg.signed.json"
PUBLIC="$HOME/.config/masqelec/gaming-producer/navigation-public.pem"
PRIVATE="$HOME/.local/share/masqelec/gamingcloud/keys/navigation-signing.pem"
ROOT=5e0289d39aad075f30270cb4e23291946f76cdd299c7d79c1ecf5c5ed247ce10
SALT=7169457ee398e7fcabb166a920da26d68754ff9580e0486405672b790b545d5f
TREEHASH=f078c07e8d6250539f554851b8dc6dd502bd1391a0aa38fceb6bd442ae61a4c1
REMOTE="ports/.masqelec-squashfs-lab/smg/$HASH/galaxy.squashfs"
cat > "$RUN/profile.json" <<'JSON'
{"Amlogic-ng.arm":{"strategy":"PRELOAD_PROGRESSIVE","preload_bytes":536870912,"priority_blocks":[],"background_bytes_s":4194304,"read_ahead_mib":16,"read_chunk_mib":4,"read_streams":4,"adaptive":true,"validated":false}}
JSON
python3 tools/gaming_squashfs_prepare.py --image "$IMAGE" --native-manifest "$MANIFEST" --public "$PUBLIC" --private "$PRIVATE" --profile "$RUN/profile.json" --profile-revision 2 --remote "$REMOTE" --expected-sha256 "$HASH" --output "$RUN/descriptor.json" --verity-tree "$TREE" --verity-root "$ROOT" --verity-salt "$SALT" --verity-tree-sha256 "$TREEHASH"
sudo -v
systemctl is-active gaming-cloud.service
rclone mount users_gaming_1: "$WORK/remote" --config "$HOME/.config/rclone/account3.conf" --read-only --allow-other --cache-dir "$WORK/cache" --vfs-cache-mode full --vfs-cache-max-size 6G --vfs-cache-min-free-space 4G --vfs-cache-max-age 720h --vfs-cache-poll-interval 10s --vfs-read-chunk-size 4M --vfs-read-chunk-streams 4 --vfs-read-ahead 16M --buffer-size 8M --log-file "$RUN/rclone.log" --log-level INFO &
PID=$!
CTRL=
cleanup() {
  if [ -n "$CTRL" ]; then kill "$CTRL" 2>/dev/null || true; wait "$CTRL" 2>/dev/null || true; fi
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
printf 'MEDIA\n' > "$RUN/activity"
touch "$RUN/adaptive.log"
(
  for i in $(seq 1 90); do
    grep -q '^BACKGROUND_STATE=MEDIA ' "$RUN/adaptive.log" && break
    sleep 1
  done
  grep -q '^BACKGROUND_STATE=MEDIA ' "$RUN/adaptive.log"
  sleep 3
  printf 'FOREGROUND\n' > "$RUN/activity.tmp"; mv -f "$RUN/activity.tmp" "$RUN/activity"
  for i in $(seq 1 10); do
    grep -q '^BACKGROUND_STATE=FOREGROUND ' "$RUN/adaptive.log" && break
    sleep 1
  done
  grep -q '^BACKGROUND_STATE=FOREGROUND ' "$RUN/adaptive.log"
  sleep 3
  printf 'IDLE\n' > "$RUN/activity.tmp"; mv -f "$RUN/activity.tmp" "$RUN/activity"
) &
CTRL=$!
sudo env PYTHONPATH="$PYTHONPATH" /usr/bin/python3 tools/gaming_squashfs_verity_lab.py --descriptor "$RUN/descriptor.json" --native-manifest "$MANIFEST" --public "$PUBLIC" --tree "$TREE" --remote-root "$WORK/remote" --cache-root "$WORK/cache" --phase adaptive --lab-activity-file "$RUN/activity" --background-blocks 16 | tee -a "$RUN/adaptive.log"
wait "$CTRL"; CTRL=
grep -q '^BACKGROUND_STATE=MEDIA ' "$RUN/adaptive.log"
grep -q '^BACKGROUND_STATE=FOREGROUND ' "$RUN/adaptive.log"
grep -Eq '^BACKGROUND_STATE=(RUNNING|THROTTLED) ' "$RUN/adaptive.log"
grep -q '^BACKGROUND_WINDOW=PASS VERIFIED_BYTES=603979776$' "$RUN/adaptive.log"
grep -q '^RESERVATION_RELEASED=PASS$' "$RUN/adaptive.log"
sleep 25
python3 - "$WORK/cache/vfsMeta/users_gaming_1/$REMOTE" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    meta=json.load(f)
assert meta["Dirty"] is False
end=0
for r in sorted(meta["Rs"], key=lambda x:x["Pos"]):
    if r["Pos"]>end: break
    end=max(end, r["Pos"]+r["Size"])
assert end>=603979776, end
print("PERSISTENT_PREFIX_BYTES="+str(end))
PY
sudo du -sh "$WORK/cache"
cleanup
trap - EXIT
systemctl is-active gaming-cloud.service
echo "LAB=$RUN"
echo "R01_J8_B_UBUNTU=PASS"
echo "PRODUCTION=HOLD"
)
```

If the synthetic controller cannot observe the expected state within the
window, the experiment fails (never reinterpret it as PASS). Retain logs.
Do not force-remove any residual LOOP/mapping or clear the lease.
