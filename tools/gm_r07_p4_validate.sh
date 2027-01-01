#!/usr/bin/env bash
# Synthetic only. No signing, publication, service or mount operations.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for name in p4-tests.log simulation-a.json simulation-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
bash "$HERE/tools/gm_r07_p3_validate.sh" "$AUDIT"
python3 -m unittest -v test_gm_r07_port_simulator 2>&1 | tee "$AUDIT/p4-tests.log"
for side in a b; do
    python3 "$HERE/tools/gaming_manager_port_simulator.py" \
      --port "$AUDIT/port.json" --draft "$AUDIT/profile-$side.json" > "$AUDIT/simulation-$side.json"
done
cmp "$AUDIT/simulation-a.json" "$AUDIT/simulation-b.json"
python3 - "$AUDIT" <<'PY'
from pathlib import Path
import sys
from lib import native_port_manifest as native
audit=Path(sys.argv[1])
r=native.decode((audit/"simulation-a.json").read_bytes())
assert r["reference_link_bps"]==100000000
assert len(r["results"])==10
assert {row["target"] for row in r["results"]}=={"Amlogic-ng.arm","Amlogic-ne.aarch64"}
assert all(row["physical_validation"]=="PENDING" for row in r["results"])
assert r["validated"] is False and r["eligible_for_signing"] is False
assert r["signed"] is False and r["published"] is False
print("GM_R07_P4_SCENARIOS=PASS")
PY
sha256sum "$AUDIT/simulation-a.json" "$AUDIT/simulation-b.json"
echo 'GM_R07_P4_REAL_BUNDLE=PASS'
echo 'GM_R07_P4_DETERMINISM=PASS'
echo 'GM_R07_P4=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
