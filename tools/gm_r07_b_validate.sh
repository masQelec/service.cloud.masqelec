#!/usr/bin/env bash
# Synthetic only. No mounts, root operations, services or real gaming content.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for tool in mksquashfs unsquashfs veritysetup; do
    command -v "$tool" >/dev/null || { echo "HOLD: falta $tool"; exit 1; }
done
test ! -e "$AUDIT/synthetic-a"
test ! -e "$AUDIT/synthetic-b"
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
export GM_R07_B_REQUIRE_REAL=1 GM_R07_B_AUDIT="$AUDIT"
python3 -m unittest -v test_gm_r07_squashfs_build test_gaming_squashfs_foundation test_gaming_squashfs_verity 2>&1 | tee "$AUDIT/gm-r07-b-tests.log"
for file in game.squashfs hash.verity inventory.json report.json; do
    cmp "$AUDIT/synthetic-a/$file" "$AUDIT/synthetic-b/$file"
done
sha256sum "$AUDIT/synthetic-a/"{game.squashfs,hash.verity,inventory.json,report.json} | tee "$AUDIT/sha256.txt"
echo 'GM_R07_B_SYNTHETIC=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
