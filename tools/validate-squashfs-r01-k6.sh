#!/usr/bin/env bash
set -euo pipefail
cd "$HOME/GitHub/service.cloud.masqelec"
export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
python3 -m unittest -v test_gaming_squashfs_runtime test_gaming_squashfs_session test_gaming_squashfs_volume test_gaming_squashfs_adaptive test_gaming_squashfs_verity test_gaming_squashfs_foundation test_gaming_cache_inventory test_r32_cloud_performance test_r26_native_owner test_r26_native_activation test_r26_native_attach test_r26_native_protocol test_gaming_ipc test_gaming_historical_recovery test_gaming_projection test_gaming_projection_ready
WORK="$HOME/squashfs-r01-j4.dpP2lm"
test -d "$WORK/cache"
test -d "$WORK/remote"
if mountpoint -q "$WORK/remote"; then echo LAB_ALREADY_MOUNTED; exit 1; fi
# Use the most recently modified existing J8-B descriptor, authenticated below.
DESCRIPTOR="$(find "$WORK" -maxdepth 2 -name descriptor.json -path '*/j8b.*/descriptor.json' -printf '%T@ %p\n' | sort -nr | head -n1 | cut -d' ' -f2-)"
test -f "$DESCRIPTOR"
RUN="$(mktemp -d "$WORK/k6.XXXXXX")"
sudo -v
systemctl is-active gaming-cloud.service
RCLONE="$(command -v rclone)"
"$RCLONE" version | grep -q "^rclone v1\.76\.1$"
"$RCLONE" mount users_gaming_1: "$WORK/remote" --config "$HOME/.config/rclone/account3.conf" --read-only --allow-other --cache-dir "$WORK/cache" --vfs-cache-mode full --vfs-cache-max-size 6G --vfs-cache-min-free-space 4G --vfs-cache-max-age 720h --vfs-cache-poll-interval 10s --vfs-read-chunk-size 4M --vfs-read-chunk-streams 4 --vfs-read-ahead 16M --buffer-size 8M --log-file "$RUN/rclone.log" --log-level INFO &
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
echo "R01_K2B_K6_UBUNTU=PASS"
echo "LOG=$RUN/preload.log"
