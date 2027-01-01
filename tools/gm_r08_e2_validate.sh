#!/usr/bin/env bash
# No service restart, no production key, no publication.
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?private audit directory}")"
[[ "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
python3 -m unittest -v test_gm_r08_e2_lan test_r01_o13 test_gm_r08_port_tasks
if [[ -n "${2:-}" ]]; then
    python3 - "$AUDIT" "$2" <<'PY'
from pathlib import Path
import sys
import gaming_manager_port_tasks as tasks
from lib import gaming_runtime_evidence_export as ex
audit, config = map(Path,sys.argv[1:])
r=tasks.execute("port-galaxy-check",tasks.pinned_request("port-galaxy-check",ex.decode(ex.private_read(config,16384),16384)),audit)
assert r["result"]["status"]=="LOCAL_INTEGRITY_PASS"
assert not any(r[k] for k in ("validated","signed","published","image_rebuilt","catalog_modified"))
print(r["result"]["integrity"])
print("GM_R08_E2_GALAXY_LOCAL_INTEGRITY=PASS")
PY
else
    echo 'GM_R08_E2_GALAXY_LOCAL_INTEGRITY=HOLD_INPUTS'
fi
echo 'GM_R08_E2_SOURCE=PASS_LAB'
echo 'TRANSPORT_REAL=HOLD; PHYSICAL_VALIDATION=HOLD; CATALOG_PUBLICATION=NO'
