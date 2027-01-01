#!/usr/bin/env bash
# Integrate the audited code and run exactly one explicitly approved local seal.
set -euo pipefail
umask 077
CLOUD="$1"
AUDIT="$2"
COMMIT="$3"
STATE="$HOME/.local/state/masqelec/gaming-manager"
CANDIDATE="$AUDIT/candidate"
[[ "$(git -C "$CANDIDATE" rev-parse HEAD)" == "$COMMIT" ]]
[[ "$(git -C "$CLOUD" symbolic-ref --short HEAD)" == 21 ]]
git -C "$CLOUD" diff --quiet
git -C "$CLOUD" diff --cached --quiet
git -C "$CLOUD" merge-base --is-ancestor "$COMMIT" origin/21
if pgrep -u "$UID" -f '[g]aming_manager_desktop.py' >/dev/null; then
    echo "HOLD: cierra Gaming Manager antes de integrar"
    exit 2
fi
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
python3 - "$STATE" <<'PY'
from pathlib import Path
import sys
from gaming_manager_queue import PersistentJobs
from gaming_manager_desktop_model import TERMINAL
q=PersistentJobs(Path(sys.argv[1]))
if any(row["status"] not in TERMINAL for row in q.rows.values()):
    raise SystemExit("HOLD: tareas activas")
print("QUEUE_IDLE=PASS")
PY
echo "===== REGRESIONES ====="
env -u DISPLAY -u WAYLAND_DISPLAY python3 -m unittest -q     test_gm_r10_fix2 test_gm_r01_mixed_manager     test_r26_gaming_manager_operations test_r26_n22     test_r26_n22_final_workspace test_r26_gaming_manager_desktop     test_gm_r10_rclone |& tee "$AUDIT/regressions.log"
sha256sum "$STATE/active-library.json" > "$AUDIT/active.sha256"
systemctl show gaming-cloud.service -p MainPID -p ActiveState > "$AUDIT/cloud.before"
findmnt -n -M "$HOME/GamingCloud" -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.before"
preserved() {
    local rc=$?
    trap - EXIT
    set +e
    sha256sum -c "$AUDIT/active.sha256" &&
    systemctl show gaming-cloud.service -p MainPID -p ActiveState > "$AUDIT/cloud.after" &&
    findmnt -n -M "$HOME/GamingCloud" -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.after" &&
    cmp -s "$AUDIT/cloud.before" "$AUDIT/cloud.after" &&
    cmp -s "$AUDIT/mount.before" "$AUDIT/mount.after"
    local status=$?
    if [[ "$status" == 0 ]]; then
        echo "ACTIVE_POINTER_AND_MOUNT_PRESERVED=PASS"
    else
        echo "PRESERVATION=HOLD"
        rc=2
    fi
    echo "AUDIT_PATH=$AUDIT"
    exit "$rc"
}
trap preserved EXIT
echo "===== INTEGRACION ====="
git -C "$CLOUD" merge --ff-only "$COMMIT"
export PYTHONPATH="$CLOUD/tools:$CLOUD/service.cloud.masqelec"
# Reload only the Manager's Python worker, not gaming-cloud.service.
systemctl --user restart masqelec-gaming-manager.service
systemctl --user is-active --quiet masqelec-gaming-manager.service
echo "MANAGER_WORKER_RELOADED=PASS"
echo "===== FIRMA LOCAL POR LA COLA REAL ====="
python3 "$CLOUD/tools/gm_r10_fix2_real.py" --state "$STATE" |& tee "$AUDIT/real-seal.log"
echo "GM_R10_FIX2_REAL=PASS"
