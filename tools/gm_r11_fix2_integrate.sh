#!/usr/bin/env bash
# FIX2 validation; strictly local/synthetic; no OneDrive write or publication.
set -euo pipefail
umask 077
CLOUD="$1"
AUDIT="$2"
COMMIT="$3"
CANDIDATE="$AUDIT/candidate"
STATE="$HOME/.local/state/masqelec/gaming-manager"
[[ "$(git -C "$CANDIDATE" rev-parse HEAD)" == "$COMMIT" ]]
[[ "$(git -C "$CLOUD" symbolic-ref --short HEAD)" == 21 ]]
git -C "$CLOUD" diff --quiet
git -C "$CLOUD" diff --cached --quiet
git -C "$CLOUD" merge-base --is-ancestor HEAD "$COMMIT"
git -C "$CLOUD" merge-base --is-ancestor "$COMMIT" origin/21
if pgrep -u "$UID" -f '[g]aming_manager_desktop.py' >/dev/null; then
    echo "HOLD: cierra Gaming Manager antes de integrar"
    exit 2
fi
[[ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]] || { echo "HOLD: ejecuta en una terminal de GNOME"; exit 2; }
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
python3 - "$STATE" "$AUDIT" <<'PYCODE'
import json,sys,hashlib
from pathlib import Path
state,audit=map(Path,sys.argv[1:])
files=[state/"active-library.json"]
active=json.loads(files[0].read_bytes())
files.append(Path(active["database"]))
for job in sorted(state.glob("job-*")):
    row=job/"job.json"
    if not row.is_file(): continue
    doc=json.loads(row.read_bytes())
    if doc["status"] in {"RUNNING","QUEUED"}:
        raise SystemExit("HOLD: espera a que terminen las tareas de Gaming Manager")
    files.append(row)
    for name in ("plan.json","result/plan.json","result/report.json"):
        f=job/name
        if f.is_file() and doc["action"] in {"plan","import","seal"}: files.append(f)
with (audit/"preservation.sha256").open("w") as out:
    for f in files:
        with f.open("rb") as stream:
            out.write(hashlib.file_digest(stream,"sha256").hexdigest()+"  "+str(f)+"\n")
PYCODE
findmnt -M "$HOME/GamingCloud" -n -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.before"
systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.before"
preserved() {
    sha256sum --quiet -c "$AUDIT/preservation.sha256" &&
    findmnt -M "$HOME/GamingCloud" -n -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.after" &&
    cmp -s "$AUDIT/mount.before" "$AUDIT/mount.after" &&
    systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.after" &&
    cmp -s "$AUDIT/worker.before" "$AUDIT/worker.after"
}
echo "===== REGRESIONES GTK4 E IMPORTACION SINTETICA ====="
if ! python3 -m unittest -v test_gm_r11_appearance test_gm_r11_fix2_import test_gaming_import_transfer test_r26_gaming_manager_operations.OperationsTests.test_import_plan_exact_and_snapshot test_r26_gaming_manager_operations.OperationsTests.test_explicit_approval_flags test_gm_r11_premium.Premium.test_only_one_frontend > "$AUDIT/tests.log" 2>&1; then
    tail -45 "$AUDIT/tests.log"; exit 2
fi
tail -6 "$AUDIT/tests.log"
echo "===== GTK4 REAL, SIN ESCRITURAS ====="
if ! timeout 120 python3 "$CANDIDATE/tools/gaming_manager_desktop.py" --state "$STATE" --smoke > "$AUDIT/gui.log" 2>&1; then
    tail -35 "$AUDIT/gui.log"; exit 2
fi
grep -Fx 'GM_R11_GUI_SMOKE=PASS' "$AUDIT/gui.log"
python3 - "$AUDIT/gui.log" <<'PY'
import json,sys
prefix="GM_R11_APPEARANCE="
rows=[json.loads(line[len(prefix):]) for line in open(sys.argv[1]) if line.startswith(prefix)]
assert len(rows)==1,"APPEARANCE_REPORT_MISSING"
r=rows[0]
if r["selected_icon_theme"]:
    assert r["selected_icon_theme"]==r["effective_icon_theme"],"ICON_THEME_MISMATCH"
print("ICON_THEME_SYNC=PASS")
print("GTK4_THEME_STATUS="+r["appearance"])
print("GTK4_SELECTED_CSS="+json.dumps({"path":r["selected_css_path"],"errors":r["css_errors"],"sources":r["css_error_sources"]},ensure_ascii=False))
print("GTK4_USER_CSS="+json.dumps(r["user_css"],ensure_ascii=False))
if r["appearance"] in ("GTK4_CSS_NOT_FOUND","GTK4_CSS_REJECTED"):
    print("AVISO: el tema seleccionado no dispone de CSS GTK4 utilizable; se conserva el estilo nativo.")
PY
preserved
git -C "$CLOUD" merge --ff-only "$COMMIT"
preserved
echo "GM_R11_FIX2=PASS"
echo "INSTALLED_COMMIT=$(git -C "$CLOUD" rev-parse HEAD)"
echo "CATALOG_PUBLICATION=NO; IMPORT=NO; SIGNING=NO; SERVICES_RESTARTED=NO; GNOME_SETTINGS_WRITTEN=NO"
echo "AUDIT_PATH=$AUDIT"
