#!/usr/bin/env bash
# Run as the normal Ubuntu user, after closing Gaming Manager.
# Source: detached, verified C4 candidate. No GamingCloud service changes.
set -euo pipefail
umask 077
CANDIDATE="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(realpath "${1:?Permanent Cloud repository}")"
AUDIT="$(realpath "${2:?Private audit directory}")"
TARGET="${3:?Exact candidate commit}"
STATE="$HOME/.local/state/masqelec/gaming-manager"
DB="$HOME/GitHub/gamingcloud-scraper/skyscraper/state/editorial.sqlite3"
DESKTOP="$HOME/.local/share/applications/masqelec-gaming-manager.desktop"
UNIT=masqelec-gaming-manager.service
export STATE DB AUDIT
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
exec > >(tee "$AUDIT/integration.log") 2>&1
test "$(git -C "$CANDIDATE" rev-parse HEAD)" = "$TARGET"
test "$(git -C "$REPO" symbolic-ref --short HEAD)" = 21
test -z "$(git -C "$REPO" status --porcelain --untracked-files=no)"
OLD="$(git -C "$REPO" rev-parse HEAD)"
git -C "$REPO" merge-base --is-ancestor "$OLD" "$TARGET"
printf '%s\n' "$OLD" > "$AUDIT/previous-source.txt"
git -C "$REPO" ls-files --others --exclude-standard -z > "$AUDIT/untracked.before"

idle() {
    if pgrep -u "$(id -u)" -f '[g]aming_manager_desktop.py' >/dev/null; then
        echo 'HOLD: cierra Gaming Manager antes de continuar.'
        return 1
    fi
    python3 - <<'PY'
import os,json
from pathlib import Path
for p in Path(os.environ["STATE"]).glob("job-*/job.json"):
    assert json.loads(p.read_text())["status"] in {"DONE","FAILED","CANCELLED","INTERRUPTED"}, "QUEUE_NOT_IDLE"
PY
}
editorial_invariants() {
    find "$STATE" -mindepth 2 -maxdepth 2 -name job.json -print0 | sort -z | xargs -0 -r sha256sum
    sha256sum "$STATE/editorial.sqlite3" "$DB"
}
invariants() {
    systemctl show gaming-cloud.service -p ActiveState -p MainPID -p NRestarts
    findmnt -rn -o ID,TARGET,FSTYPE,OPTIONS --mountpoint "$HOME/GamingCloud"
    git -C "$HOME/GitHub/cloud.masqelec" ls-remote origin refs/heads/lab/gaming-catalog-v2
    editorial_invariants
}
library() {
    python3 - "$1" <<'PY'
import json,os,sys
from pathlib import Path
from gaming_manager_workspace import read
from gaming_manager_desktop_model import Library
from lib import gaming_catalog as c
a=read(Path(os.environ["STATE"]))
expected=json.loads((Path(os.environ["AUDIT"])/"active-library.before.json").read_text())
if sys.argv[1]=="after":
    expected["database"]=os.environ["DB"]
assert a==expected, "WORKSPACE_FIELDS_CHANGED"
lib=Library.load(a["dist"],a["ref"],a["public-key"],a["stage"],a["database"])
assert len(lib.games)==3490
assert lib.manifest["revision"]==18 and lib.manifest["generation"]==a["generation"]=="6207210d77aa967a6a12a5108bb2e518b56d91035d17065483dd112953aef3b7"
assert dict(lib.counts())=={"READY":3401,"INCOMPLETE":88,"NATIVE":1}
galaxy="gc-ad2a618c077dfc0c78e4b189167d1b50"
assert lib.games[galaxy]["title"]=="Super Mario Galaxy" and lib.state(galaxy)=="NATIVE"
assert galaxy not in lib.resolver
assert c.digest(lib.image("gc-bd05cd1e9692ec60609c2dc50def5b6d","logo"))=="dd87d2cee319b0f8fff8a3d2df8814ce7c73fbe1a9069d804bc4cf57847b4524"
print("ACTIVE_LIBRARY=PASS", dict(lib.counts()), "DATABASE="+a["database"])
PY
}

echo '===== PRECONDICIONES ====='
idle
systemctl --user is-active --quiet "$UNIT"
cp -p "$STATE/active-library.json" "$AUDIT/active-library.before.json"
python3 - <<'PY'
import json,os
from pathlib import Path
state=Path(os.environ["STATE"])
a=json.loads((state/"active-library.json").read_text())
assert a["database"]==str(state/"editorial.sqlite3"), "EXPECTED_OLD_DATABASE"
PY
library before
invariants > "$AUDIT/before.txt"
editorial_invariants > "$AUDIT/editorial-before.txt"
grep -q '^ActiveState=active$' "$AUDIT/before.txt"
grep -q 'fuse.rclone rw,' "$AUDIT/before.txt"
grep -q '^2ffc6bdac44635ff136fa0f0cb7115329371d84c[[:space:]]' "$AUDIT/before.txt"
python3 "$CANDIDATE/tools/gaming_manager_gnome.py" --output "$AUDIT/masqelec-gaming-manager.desktop"
if [[ -L "$DESKTOP" || -e "$DESKTOP" ]]; then
    test ! -L "$DESKTOP"
    cmp "$DESKTOP" "$AUDIT/masqelec-gaming-manager.desktop"
    desktop_existing=1
else
    desktop_existing=0
fi
echo '===== REGRESIONES C4 ====='
python3 -m unittest test_gm_r01_c2_c4

# Changes begin here. On any failure restore only known state, then restart
# the Manager worker. Refuse rollback if new jobs or an unrelated pointer appear.
stopped=0
rollback() {
    result=$?
    trap - EXIT
    if [[ $result == 0 ]]; then
        echo 'GM_R01_C2_C4=PASS'
    else
        echo 'GM_R01_C2_C4=HOLD'
        if [[ $stopped == 1 ]]; then
            if (
                idle || exit 1
                editorial_invariants > "$AUDIT/editorial-rollback.txt" || exit 1
                cmp "$AUDIT/editorial-before.txt" "$AUDIT/editorial-rollback.txt" || exit 1
                systemctl --user stop "$UNIT" || exit 1
                python3 - <<'PYROLL' || exit 1
import json,os
from pathlib import Path
from gaming_manager_editorial_db import exclusive_file
from gaming_import_transfer import lock
from gaming_remote_qualification import STATE as LEASE
from gaming_manager_workspace import read,choose
state=Path(os.environ["STATE"])
old=json.loads((Path(os.environ["AUDIT"])/"active-library.before.json").read_text())
db=Path(os.environ["DB"])
with lock(LEASE), exclusive_file(db.parent/"worker.lock"), exclusive_file(state/"desktop.lock"):
    current=read(state)
    if current!=old:
        if current!={**old,"database":str(db)}:
            raise ValueError("ROLLBACK_WORKSPACE_CHANGED")
        choose(state,current,database=old["database"],database_only=True)
PYROLL
                if [[ $desktop_existing == 0 && -f "$DESKTOP" ]]; then
                    test ! -L "$DESKTOP" || exit 1
                    cmp "$DESKTOP" "$AUDIT/masqelec-gaming-manager.desktop" || exit 1
                    rm -- "$DESKTOP" || exit 1
                    update-desktop-database "$(dirname "$DESKTOP")" || exit 1
                fi
                if [[ "$(git -C "$REPO" rev-parse HEAD)" == "$TARGET" && "$OLD" != "$TARGET" ]]; then
                    git -C "$REPO" reset --keep "$OLD" || exit 1
                fi
                test "$(git -C "$REPO" rev-parse HEAD)" = "$OLD" || exit 1
                systemctl --user start "$UNIT" || exit 1
                systemctl --user is-active --quiet "$UNIT" || exit 1
            ); then
                echo 'ROLLBACK=PASS'
            else
                echo 'ROLLBACK=HOLD; revisar antes de otro cambio'
            fi
        fi
    fi
    echo "AUDIT_PATH=$AUDIT"
    exit "$result"
}
trap rollback EXIT

echo '===== INTEGRACION PERMANENTE ====='
idle
stopped=1
systemctl --user stop "$UNIT"
idle
git -C "$REPO" merge --ff-only --no-overwrite-ignore "$TARGET"
test "$(git -C "$REPO" rev-parse HEAD)" = "$TARGET"
git -C "$REPO" ls-files --others --exclude-standard -z > "$AUDIT/untracked.after"
cmp "$AUDIT/untracked.before" "$AUDIT/untracked.after"
# Fresh SQLite backups under the same leases used by the pinned worker.
mkdir -m 700 "$AUDIT/sqlite"
python3 "$REPO/tools/gaming_manager_editorial_db.py" --state "$STATE" --audit "$AUDIT/sqlite" --activate-equivalent | tee "$AUDIT/editorial.json"
python3 - <<'PYREPORT'
import json,os
from pathlib import Path
report=json.loads((Path(os.environ["AUDIT"])/"editorial.json").read_text())
assert report["editorial_equivalent"] and report["activated"], "ACTIVATION_NOT_VERIFIED"
PYREPORT
export PYTHONPATH="$REPO/tools:$REPO/service.cloud.masqelec:$REPO/tests"
library after
python3 "$REPO/tools/gaming_manager_gnome.py" --install
cmp "$DESKTOP" "$AUDIT/masqelec-gaming-manager.desktop"
invariants > "$AUDIT/after.txt"
diff -u "$AUDIT/before.txt" "$AUDIT/after.txt"
systemctl --user start "$UNIT"
sleep 1
systemctl --user is-active --quiet "$UNIT"
PID="$(systemctl --user show "$UNIT" -p MainPID --value)"
test "$PID" -gt 0
tr '\0' '\n' < "/proc/$PID/cmdline" | grep -Fx "$REPO/tools/gaming_manager_queue.py"
invariants > "$AUDIT/after-start.txt"
diff -u "$AUDIT/before.txt" "$AUDIT/after-start.txt"
echo 'CATALOG_PUBLICATION=NO; GAMINGCLOUD_RESTARTED=NO; DATABASE_FILES_PRESERVED=YES'
echo "INSTALLED_COMMIT=$TARGET"
