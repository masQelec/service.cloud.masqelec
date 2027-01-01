#!/usr/bin/env bash
# Appearance-only validation; no operational task or publication.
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
sha256sum "$STATE/active-library.json" > "$AUDIT/active.sha256"
systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.before"
preserved() {
    sha256sum -c "$AUDIT/active.sha256" &&
    systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.after" &&
    cmp -s "$AUDIT/worker.before" "$AUDIT/worker.after"
}
echo "===== PRUEBAS DE APARIENCIA ====="
python3 -m unittest -v test_gm_r11_appearance |& tee "$AUDIT/tests.log"
echo "===== GTK4 REAL, SIN ESCRITURAS ====="
timeout 120 python3 "$CANDIDATE/tools/gaming_manager_desktop.py" --state "$STATE" --smoke |& tee "$AUDIT/gui.log"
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
if r["appearance"] in ("GTK4_CSS_NOT_FOUND","GTK4_CSS_REJECTED"):
    print("AVISO: el tema seleccionado no dispone de CSS GTK4 utilizable; se conserva el estilo nativo.")
PY
preserved
git -C "$CLOUD" merge --ff-only "$COMMIT"
preserved
echo "GM_R11_FIX1=PASS"
echo "INSTALLED_COMMIT=$(git -C "$CLOUD" rev-parse HEAD)"
echo "CATALOG_PUBLICATION=NO; SIGNING=NO; SERVICES_RESTARTED=NO; GNOME_SETTINGS_WRITTEN=NO"
echo "AUDIT_PATH=$AUDIT"
