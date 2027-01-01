#!/usr/bin/env bash
# Synthetic only; local audit directory, no active state or publication.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for name in p1-tests.log port.json analysis-a.json analysis-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
bash "$HERE/tools/gm_r07_b_validate.sh" "$AUDIT"
python3 -m unittest -v test_gm_r07_port_analyzer test_gaming_squashfs_predictive 2>&1 | tee "$AUDIT/p1-tests.log"
python3 - "$AUDIT" <<'PY'
from pathlib import Path
import sys
from lib import native_port_manifest as native
audit = Path(sys.argv[1])
entries = native.decode((audit/"synthetic-a"/"inventory.json").read_bytes())
port = native.draft({"port_id":"synthetic-port","title":"Synthetic port","variant":"synthetic-v1",
                     "remote_slug":"synthetic-port","engine":{"name":"synthetic.aarch64",
                     "abi":"aarch64","adapter":"synthetic-v1","sha256":"a"*64},
                     "runtime_targets":["Amlogic-ng.arm","Amlogic-ne.aarch64"],"entries":entries})
with (audit/"port.json").open("xb") as f:
    f.write(native.canonical(port))
PY
for side in a b; do
    python3 "$HERE/tools/gaming_manager_port_analyzer.py" \
      --port "$AUDIT/port.json" --build-dir "$AUDIT/synthetic-$side" > "$AUDIT/analysis-$side.json"
done
cmp "$AUDIT/analysis-a.json" "$AUDIT/analysis-b.json"
sha256sum "$AUDIT/analysis-a.json" "$AUDIT/analysis-b.json"
echo 'GM_R07_P1_REAL_BUNDLE_ANALYSIS=PASS'
echo 'GM_R07_P1_DETERMINISM=PASS'
echo 'GM_R07_P1=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
