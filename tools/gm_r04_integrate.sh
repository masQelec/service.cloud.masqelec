#!/usr/bin/env bash
# Detached candidates and normal Ubuntu user. No live scraper calls or mount changes.
set -euo pipefail
umask 077
CLOUD="$(realpath "${1:?Permanent Cloud repo}")"
AUDIT="$(realpath "${2:?Private audit directory}")"
CLOUD_COMMIT="${3:?Cloud commit}"
EXPECTED_GENERATION="${4:?Explicitly homologated active generation}"
ARCHIVE="$(realpath "${5:?LaunchBox archive}")"
ARCHIVE_SHA="${6:?LaunchBox archive SHA256}"
[[ "$EXPECTED_GENERATION" =~ ^[0-9a-f]{64}$ ]] || { echo "HOLD: INVALID_EXPECTED_GENERATION"; exit 1; }
CANDIDATE="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$HOME/.local/state/masqelec/gaming-manager"
UNIT=masqelec-gaming-manager.service
export STATE EXPECTED_GENERATION
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
exec > >(tee "$AUDIT/integration.log") 2>&1
old_cloud=$(git -C "$CLOUD" rev-parse HEAD)
test "$(git -C "$CLOUD" symbolic-ref --short HEAD)" = 21
test -z "$(git -C "$CLOUD" status --porcelain --untracked-files=no)"
git -C "$CLOUD" merge-base --is-ancestor "$old_cloud" "$CLOUD_COMMIT"
test "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$CLOUD_COMMIT"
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
    git -C "$HOME/GitHub/skyscraper" rev-parse HEAD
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
python3 -m unittest test_gm_r04_launchbox test_gm_r02_repair test_gm_r01_c2_c4 test_gm_r01_mixed_manager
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
echo '===== INDEXAR LAUNCHBOX SIN DESCARGAR IMAGENES ====='
python3 "$CANDIDATE/tools/gaming_manager_launchbox.py" --archive "$ARCHIVE" --sha256 "$ARCHIVE_SHA"
python3 "$CANDIDATE/tools/gaming_manager_launchbox.py" --state "$STATE" > "$AUDIT/launchbox-plan.json"
python3 - "$AUDIT/launchbox-plan.json" <<'PY'
import json,sys
from collections import Counter
doc=json.load(open(sys.argv[1]))
print("LAUNCHBOX_MATCHES=",dict(Counter(r["status"] for r in doc["rows"])))
print("RECOVERABLE_FIELDS=",dict(Counter(f for r in doc["rows"] for f in r.get("recoverable",[]))))
print("ALL_FIELDS_AVAILABLE=",sum(set(r["missing"])==set(r.get("recoverable",[])) for r in doc["rows"]))
print("TRANSLATIONS_PENDING=",sum("translation_request" in r for r in doc["rows"]))
PY
stopped=0
finish() {
    rc=$?
    trap - EXIT
    if [[ $rc == 0 ]]; then
        echo 'GM_R04_CODE_INTEGRATION=PASS'
    else
        echo 'GM_R04_CODE_INTEGRATION=HOLD'
        if [[ $stopped == 1 ]]; then
            if (idle || exit 1; systemctl --user stop "$UNIT" || exit 1
                invariants > "$AUDIT/rollback-check.txt" || exit 1
                cmp "$AUDIT/before.txt" "$AUDIT/rollback-check.txt" || exit 1
                if [[ "$(git -C "$CLOUD" rev-parse HEAD)" == "$CLOUD_COMMIT" ]]; then git -C "$CLOUD" reset --keep "$old_cloud" || exit 1; fi
                test "$(git -C "$CLOUD" rev-parse HEAD)" = "$old_cloud" || exit 1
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
git -C "$CLOUD" merge --ff-only --no-overwrite-ignore "$CLOUD_COMMIT"
test "$(git -C "$CLOUD" rev-parse HEAD)" = "$CLOUD_COMMIT"
systemctl --user start "$UNIT"
sleep 1
systemctl --user is-active --quiet "$UNIT"
PID="$(systemctl --user show "$UNIT" -p MainPID --value)"
tr '\0' '\n' < "/proc/$PID/cmdline" | grep -Fx "$CLOUD/tools/gaming_manager_queue.py"
validate_active
invariants > "$AUDIT/after.txt"
diff -u "$AUDIT/before.txt" "$AUDIT/after.txt"
echo 'CATALOG_PUBLICATION=NO; PROVIDER_REQUESTS=0; GAMINGCLOUD_RESTARTED=NO; SKYSCRAPER_MODIFIED=NO'
