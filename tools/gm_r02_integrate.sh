#!/usr/bin/env bash
# Detached candidates and normal Ubuntu user. No live scraper calls or mount changes.
set -euo pipefail
umask 077
CLOUD="$(realpath "${1:?Permanent Cloud repo}")"
SKY="$(realpath "${2:?Permanent Skyscraper repo}")"
AUDIT="$(realpath "${3:?Private audit directory}")"
CLOUD_COMMIT="${4:?Cloud commit}"
SKY_COMMIT="${5:?Skyscraper commit}"
EXPECTED_GENERATION="${6:?Explicitly homologated active generation}"
[[ "$EXPECTED_GENERATION" =~ ^[0-9a-f]{64}$ ]] || { echo "HOLD: INVALID_EXPECTED_GENERATION"; exit 1; }
CANDIDATE="$(cd "$(dirname "$0")/.." && pwd)"
SKY_CANDIDATE="$AUDIT/skyscraper-candidate"
STATE="$HOME/.local/state/masqelec/gaming-manager"
UNIT=masqelec-gaming-manager.service
export STATE EXPECTED_GENERATION
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
exec > >(tee "$AUDIT/integration.log") 2>&1
old_cloud=$(git -C "$CLOUD" rev-parse HEAD)
old_sky=$(git -C "$SKY" rev-parse HEAD)
for entry in "$CLOUD:21:$CLOUD_COMMIT" "$SKY:master:$SKY_COMMIT"; do
    IFS=: read -r repo branch commit <<< "$entry"
    test "$(git -C "$repo" symbolic-ref --short HEAD)" = "$branch"
    test -z "$(git -C "$repo" status --porcelain --untracked-files=no)"
    git -C "$repo" merge-base --is-ancestor "$(git -C "$repo" rev-parse HEAD)" "$commit"
done
test "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$CLOUD_COMMIT"
test "$(git -C "$SKY_CANDIDATE" rev-parse HEAD)" = "$SKY_COMMIT"
idle() {
    if pgrep -u "$(id -u)" -f '[g]aming_manager_desktop.py' >/dev/null; then
        echo 'HOLD: cierra Gaming Manager antes de integrar.'
        return 1
    fi
    python3 - <<'PY'
import os,json
from pathlib import Path
for p in Path(os.environ["STATE"]).glob("job-*/job.json"):
    assert json.loads(p.read_text())["status"] in {"DONE","FAILED","CANCELLED","INTERRUPTED"}, "QUEUE_NOT_IDLE"
PY
}
invariants() {
    sha256sum "$STATE/active-library.json" "$STATE/editorial.sqlite3" "$HOME/GitHub/gamingcloud-scraper/skyscraper/state/editorial.sqlite3"
    find "$STATE" -mindepth 2 -maxdepth 2 -name job.json -print0 | sort -z | xargs -0 -r sha256sum
    systemctl show gaming-cloud.service -p ActiveState -p MainPID -p NRestarts
    findmnt -rn -o ID,TARGET,FSTYPE,OPTIONS --mountpoint "$HOME/GamingCloud"
    git -C "$HOME/GitHub/cloud.masqelec" ls-remote origin refs/heads/lab/gaming-catalog-v2
}
idle
systemctl --user is-active --quiet "$UNIT"
invariants > "$AUDIT/before.txt"
grep -q 'fuse.rclone rw,' "$AUDIT/before.txt"
grep -q '^2ffc6bdac44635ff136fa0f0cb7115329371d84c[[:space:]]' "$AUDIT/before.txt"
echo '===== REGRESIONES ====='
python3 -m unittest test_gm_r02_repair
python3 -m unittest discover -s "$SKY_CANDIDATE/tools" -p test_gamingcloud_provider_editorial.py
echo '===== PLAN REAL SIN CONSULTAS A PROVEEDORES ====='
python3 "$CANDIDATE/tools/gaming_manager_repair.py" --state "$STATE" > "$AUDIT/repair-plan.json"
python3 - "$AUDIT/repair-plan.json" <<'PY'
import json,sys
from pathlib import Path
doc=json.loads(Path(sys.argv[1]).read_text())
assert doc["games"]==3490
print(json.dumps({k:v for k,v in doc.items() if k!="rows"},indent=2,ensure_ascii=False))
PY
validate_active() {
python3 - <<'PY'
import os
from pathlib import Path
from gaming_manager_workspace import read
from gaming_manager_desktop_model import Library
from lib import gaming_catalog as c
a=read(Path(os.environ["STATE"]))
lib=Library.load(a["dist"],a["ref"],a["public-key"],a["stage"],a["database"])
assert len(lib.games)==3490 and lib.manifest["revision"]==18
assert lib.manifest["generation"]==a["generation"]==os.environ["EXPECTED_GENERATION"], "ACTIVE_GENERATION_MISMATCH"
assert Path(a["database"]).resolve()==(Path.home()/"GitHub/gamingcloud-scraper/skyscraper/state/editorial.sqlite3").resolve(), "CANONICAL_DATABASE_MISMATCH"
print("ACTIVE_GENERATION="+a["generation"])
assert lib.state("gc-ad2a618c077dfc0c78e4b189167d1b50")=="NATIVE"
assert c.digest(lib.image("gc-bd05cd1e9692ec60609c2dc50def5b6d","logo"))=="dd87d2cee319b0f8fff8a3d2df8814ce7c73fbe1a9069d804bc4cf57847b4524"
print("ACTIVE_LIBRARY=PASS")
PY
}
validate_active
# Preserve the old ScreenScraper policy and its pinned worker files.
python3 - "$SKY_CANDIDATE" <<'PY'
import sys
from pathlib import Path
from lib import gaming_catalog as c
from gaming_manager_operations import WORKER_FILES
from gaming_manager_repair import ADAPTER,ADAPTER_SHA
root=Path(sys.argv[1])/"tools"
for name,digest in {**WORKER_FILES,ADAPTER:ADAPTER_SHA}.items():
    assert c.digest((root/name).read_bytes())==digest,name
print("WORKER_PINS=PASS")
PY
stopped=0
finish() {
    rc=$?
    trap - EXIT
    if [[ $rc == 0 ]]; then
        echo 'GM_R02_CODE_INTEGRATION=PASS'
    else
        echo 'GM_R02_CODE_INTEGRATION=HOLD'
        if [[ $stopped == 1 ]]; then
            if (idle || exit 1; systemctl --user stop "$UNIT" || exit 1
                invariants > "$AUDIT/rollback-check.txt" || exit 1
                cmp "$AUDIT/before.txt" "$AUDIT/rollback-check.txt" || exit 1
                if [[ "$(git -C "$CLOUD" rev-parse HEAD)" == "$CLOUD_COMMIT" ]]; then git -C "$CLOUD" reset --keep "$old_cloud" || exit 1; fi
                if [[ "$(git -C "$SKY" rev-parse HEAD)" == "$SKY_COMMIT" ]]; then git -C "$SKY" reset --keep "$old_sky" || exit 1; fi
                test "$(git -C "$CLOUD" rev-parse HEAD)" = "$old_cloud" || exit 1
                test "$(git -C "$SKY" rev-parse HEAD)" = "$old_sky" || exit 1
                systemctl --user start "$UNIT" || exit 1
                systemctl --user is-active --quiet "$UNIT" || exit 1
            ); then echo ROLLBACK=PASS; else echo ROLLBACK=HOLD; fi
        fi
    fi
    echo "AUDIT_PATH=$AUDIT"
    exit "$rc"
}
trap finish EXIT
idle
invariants > "$AUDIT/pre-merge.txt"
cmp "$AUDIT/before.txt" "$AUDIT/pre-merge.txt"
stopped=1
systemctl --user stop "$UNIT"
idle
git -C "$SKY" merge --ff-only --no-overwrite-ignore "$SKY_COMMIT"
git -C "$CLOUD" merge --ff-only --no-overwrite-ignore "$CLOUD_COMMIT"
test "$(git -C "$SKY" rev-parse HEAD)" = "$SKY_COMMIT"
test "$(git -C "$CLOUD" rev-parse HEAD)" = "$CLOUD_COMMIT"
systemctl --user start "$UNIT"
sleep 1
systemctl --user is-active --quiet "$UNIT"
PID="$(systemctl --user show "$UNIT" -p MainPID --value)"
tr '\0' '\n' < "/proc/$PID/cmdline" | grep -Fx "$CLOUD/tools/gaming_manager_queue.py"
validate_active
invariants > "$AUDIT/after.txt"
diff -u "$AUDIT/before.txt" "$AUDIT/after.txt"
echo 'CATALOG_PUBLICATION=NO; PROVIDER_REQUESTS=0; GAMINGCLOUD_RESTARTED=NO'
