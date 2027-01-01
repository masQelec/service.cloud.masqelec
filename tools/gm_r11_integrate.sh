#!/usr/bin/env bash
# Candidate smoke and preservation fence; no production task submission.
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
[[ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]] || { echo "HOLD: ejecuta desde una terminal de GNOME con sesión gráfica"; exit 2; }
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
python3 - <<'PY'
from gaming_manager_desktop import init_gtk
import gaming_manager_desktop as d
init_gtk()
print("GTK",d.Gtk.get_major_version(),d.Gtk.get_minor_version(),d.Gtk.get_micro_version())
print("Libadwaita",d.Adw.get_major_version(),d.Adw.get_minor_version(),d.Adw.get_micro_version())
assert (d.Gtk.get_major_version(),d.Gtk.get_minor_version()) >= (4,22)
assert (d.Adw.get_major_version(),d.Adw.get_minor_version()) >= (1,9)
PY
sha256sum "$STATE/active-library.json" > "$AUDIT/active.sha256"
DIST=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["dist"])' "$STATE/active-library.json")
git -C "$DIST" ls-remote --exit-code origin refs/heads/lab/gaming-catalog-v2 > "$AUDIT/remote.before"
grep -q '^2ffc6bdac44635ff136fa0f0cb7115329371d84c[[:space:]]' "$AUDIT/remote.before"
systemctl show gaming-cloud.service -p MainPID -p ActiveState > "$AUDIT/cloud.before"
systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.before"
findmnt -n -M "$HOME/GamingCloud" -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.before"
preserved() {
    local rc=$?
    trap - EXIT
    set +e
    sha256sum -c "$AUDIT/active.sha256" &&
    systemctl show gaming-cloud.service -p MainPID -p ActiveState > "$AUDIT/cloud.after" &&
    systemctl --user show masqelec-gaming-manager.service -p MainPID -p ActiveState > "$AUDIT/worker.after" &&
    findmnt -n -M "$HOME/GamingCloud" -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.after" &&
    cmp -s "$AUDIT/cloud.before" "$AUDIT/cloud.after" &&
    cmp -s "$AUDIT/worker.before" "$AUDIT/worker.after" &&
    cmp -s "$AUDIT/mount.before" "$AUDIT/mount.after" &&
    git -C "$DIST" ls-remote --exit-code origin refs/heads/lab/gaming-catalog-v2 > "$AUDIT/remote.after" &&
    cmp -s "$AUDIT/remote.before" "$AUDIT/remote.after" &&
    sha256sum -c "$AUDIT/editorial.sha256"
    if [[ $? == 0 ]]; then
        echo "ACTIVE_POINTER_DATABASE_MOUNT_SERVICES=PRESERVED"
    else
        echo "PRESERVATION=HOLD"
        rc=2
    fi
    echo "CATALOG_PUBLICATION=NO; SIGNING=NO; MASTER_MODIFIED=NO; SERVICES_RESTARTED=NO"
    echo "AUDIT_PATH=$AUDIT"
    exit "$rc"
}
trap preserved EXIT
python3 - "$STATE" "$AUDIT" <<'PY'
from pathlib import Path
import hashlib,sqlite3,sys
from gaming_manager_queue import PersistentJobs
from gaming_manager_desktop_model import Library, TERMINAL
from gaming_manager_workspace import read
from gaming_manager_preferences import load, signing_directory, verified_seal
from gaming_ubuntu_stage import GitBaseline,validate_baseline
from gaming_ubuntu_download import pinned_public
state,audit=map(Path,sys.argv[1:])
q=PersistentJobs(state)
assert all(row["status"] in TERMINAL for row in q.rows.values()),"TASKS_ACTIVE"
p=read(state)
lib=Library.load(p["dist"],p["ref"],p["public-key"],p["stage"] or None,p["database"] or None)
assert len(lib.games)==3490 and lib.state("gc-ad2a618c077dfc0c78e4b189167d1b50")=="NATIVE"
assert p["generation"]==lib.manifest["generation"]
assert lib.manifest["revision"]==18
# Verify known signed local object without signing or activating.
commit="0f37fc89e5a8f93fb5e2f9dc5faca9d3a21d1636"
m,i,r=validate_baseline(GitBaseline(p["dist"],commit),pinned_public(p["public-key"]))
assert m["revision"]==18 and len(i["games"])==3490
assert "gc-ad2a618c077dfc0c78e4b189167d1b50" in i["games"]
print("SIGNED_REV18_EXISTING=PASS")
candidate=verified_seal(state,q.rows,lib,p)
assert candidate is not None and candidate["commit"]==commit,"SIGNED_ACTIVE_GENERATION_MISMATCH"
print("ACTIVE_LIBRARY=PASS",lib.counts())
signing_directory(load(state)["key_directory"],p["public-key"],(p["dist"],p["stage"],Path.home()/"GamingCloud"))
print("SIGNING_KEY_EXISTING=PASS")
dbs={Path(p["database"]),state/"editorial.sqlite3"}
with (audit/"editorial.sha256").open("w") as out:
    for db in sorted(dbs):
        if not db.is_file():continue
        with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as conn:
            assert conn.execute("PRAGMA quick_check").fetchall()==[("ok",)]
        for path in (db,Path(str(db)+"-wal")):
            if path.is_file():out.write(hashlib.file_digest(path.open("rb"),"sha256").hexdigest()+"  "+str(path)+"\n")
PY
echo "===== REGRESIONES ====="
python3 -m unittest -q test_gm_r11_premium test_gm_r06_desktop test_r26_gaming_manager_desktop test_gm_r08_port_tasks test_gm_r10_fix2 test_gm_r10_rclone test_r26_gaming_manager_operations test_gm_r01_mixed_manager test_r26_n22 test_r26_n22_final_workspace test_gm_r02_repair test_gm_r04_launchbox |& tee "$AUDIT/regressions.log"
echo "===== PRUEBA GTK REAL (SOLO LECTURA) ====="
timeout 120 python3 "$CANDIDATE/tools/gaming_manager_desktop.py" --state "$STATE" --smoke |& tee "$AUDIT/gui.log"
grep -Fx 'GM_R11_GUI_SMOKE=PASS' "$AUDIT/gui.log"
echo "===== INTEGRAR FAST-FORWARD ====="
git -C "$CLOUD" merge --ff-only "$COMMIT"
echo "INSTALLED_COMMIT=$(git -C "$CLOUD" rev-parse HEAD)"
echo "GM_R11_PREMIUM=PASS"
