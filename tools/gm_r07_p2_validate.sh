#!/usr/bin/env bash
# Synthetic only. No mounts, services, production catalog or private keys.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for name in p2-tests.log map-a.json map-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
export GM_R07_B_REQUIRE_REAL=1
bash "$HERE/tools/gm_r07_p1_validate.sh" "$AUDIT"
python3 -m unittest -v test_gm_r07_squashfs_map 2>&1 | tee "$AUDIT/p2-tests.log"
for side in a b; do
    python3 "$HERE/tools/gaming_manager_squashfs_map.py" \
      --port "$AUDIT/port.json" --build-dir "$AUDIT/synthetic-$side" > "$AUDIT/map-$side.json"
done
cmp "$AUDIT/map-a.json" "$AUDIT/map-b.json"
sha256sum "$AUDIT/map-a.json" "$AUDIT/map-b.json"
echo 'GM_R07_P2_REAL_MAPPING=PASS'
echo 'GM_R07_P2_DETERMINISM=PASS'
echo 'GM_R07_P2=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
