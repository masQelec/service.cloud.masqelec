#!/usr/bin/env bash
# Synthetic only. No signing, publication, service or mount operations.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for name in p3-tests.log profile-a.json profile-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
bash "$HERE/tools/gm_r07_p2_validate.sh" "$AUDIT"
python3 -m unittest -v test_gm_r07_port_profiler 2>&1 | tee "$AUDIT/p3-tests.log"
for side in a b; do
    python3 "$HERE/tools/gaming_manager_port_profiler.py" \
      --port "$AUDIT/port.json" --build-dir "$AUDIT/synthetic-$side" > "$AUDIT/profile-$side.json"
done
cmp "$AUDIT/profile-a.json" "$AUDIT/profile-b.json"
python3 - "$AUDIT" <<'PY'
from pathlib import Path
import sys
from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
audit=Path(sys.argv[1])
port=native.decode((audit/"port.json").read_bytes())
result=native.decode((audit/"profile-a.json").read_bytes())
body=sq.validate(result["descriptor_draft"],port)
assert set(body["profiles"])==sq.TARGETS
assert all(p["strategy"]=="PRELOAD_FULL" and not p["validated"] for p in body["profiles"].values())
assert result["eligible_for_signing"] is False
assert result["signed"] is False and result["published"] is False
print("GM_R07_P3_V2_SAFE_FALLBACK=PASS")
PY
sha256sum "$AUDIT/profile-a.json" "$AUDIT/profile-b.json"
echo 'GM_R07_P3_REAL_BUNDLE=PASS'
echo 'GM_R07_P3_DETERMINISM=PASS'
echo 'GM_R07_P3=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
