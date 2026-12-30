#!/usr/bin/env bash
# Execute from a detached candidate worktree, as the normal Ubuntu user.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
ROOT="$PWD"
STATE="$HOME/.local/state/masqelec/gaming-manager"
AUDIT="${1:?Audit directory required}"
mkdir -p "$AUDIT"
export STATE PYTHONPATH="$ROOT/tools:$ROOT/service.cloud.masqelec:$ROOT/tests"
exec > >(tee "$AUDIT/validation.log") 2>&1
snapshot() {
    sha256sum "$STATE/active-library.json"
    find "$STATE" -mindepth 2 -maxdepth 2 -name job.json -print0 | sort -z | xargs -0 -r sha256sum
    systemctl show gaming-cloud.service -p ActiveState -p MainPID -p NRestarts
    systemctl --user show masqelec-gaming-manager.service -p ActiveState -p MainPID -p NRestarts
    findmnt -rn -o ID,TARGET,FSTYPE,OPTIONS --mountpoint "$HOME/GamingCloud"
    git -C "$HOME/GitHub/cloud.masqelec" ls-remote origin refs/heads/lab/gaming-catalog-v2
}
snapshot > "$AUDIT/before.txt"
finish() {
    result=$?
    trap - EXIT
    if ! snapshot > "$AUDIT/after.txt" || ! diff -u "$AUDIT/before.txt" "$AUDIT/after.txt"; then
        echo 'PRESERVATION=HOLD'
        result=1
    else
        echo 'PRESERVATION=PASS'
    fi
    if [[ $result == 0 ]]; then echo GM_R01_C2_C2=PASS; else echo GM_R01_C2_C2=HOLD; fi
    echo "AUDIT_PATH=$AUDIT"
    exit "$result"
}
trap finish EXIT
echo '===== REGRESIONES ====='
python3 -m unittest test_gm_r01_c2_c2 test_r26_n22_final_workspace test_r26_gaming_manager_operations test_r26_n22_fix1 test_gm_r01_mixed_manager
echo '===== BIBLIOTECA ACTIVA ====='
python3 - <<'PY'
import os
from pathlib import Path
from gaming_manager_workspace import read
from gaming_manager_desktop_model import Library
from lib import gaming_catalog as c
state=Path(os.environ["STATE"])
a=read(state)
lib=Library.load(a["dist"],a["ref"],a["public-key"],a["stage"],a["database"])
assert len(lib.games)==3490
assert lib.manifest["revision"]==18 and lib.manifest["generation"]==a["generation"]=="6207210d77aa967a6a12a5108bb2e518b56d91035d17065483dd112953aef3b7"
galaxy="gc-ad2a618c077dfc0c78e4b189167d1b50"
assert lib.games[galaxy]["title"]=="Super Mario Galaxy" and lib.state(galaxy)=="NATIVE"
assert galaxy not in lib.resolver
logo=lib.image("gc-bd05cd1e9692ec60609c2dc50def5b6d","logo")
assert c.digest(logo)=="dd87d2cee319b0f8fff8a3d2df8814ce7c73fbe1a9069d804bc4cf57847b4524"
print("ACTIVE_LIBRARY=PASS", dict(lib.counts()))
PY
echo '===== PROPIETARIO MONTAJE (SOLO LECTURA) ====='
python3 tools/gaming_manager_mount.py --inspect-owner | tee "$AUDIT/owner.json"
python3 - "$AUDIT/owner.json" <<'PY'
import json,sys
o=json.load(open(sys.argv[1]))
assert o["scope"]=="system" and o["readonly"] is False
PY
echo '===== GNOME: CANDIDATO ====='
python3 tools/gaming_manager_gnome.py --output "$AUDIT/masqelec-gaming-manager.desktop"
echo '===== SQLITE: COPIAS Y COMPARACION ====='
mkdir -m 700 "$AUDIT/sqlite"
python3 tools/gaming_manager_editorial_db.py --state "$STATE" --audit "$AUDIT/sqlite" | tee "$AUDIT/editorial.json"
echo 'CATALOG_PUBLICATION=NO; DATABASE_ACTIVATION=NO; MOUNT_TRANSITION=NO; GNOME_INSTALL=NO'
