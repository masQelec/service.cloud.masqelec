#!/usr/bin/env bash
# Real Ubuntu preservation gate; no import, provider, signing or publication.
set -euo pipefail
umask 077
CLOUD="$1"; AUDIT="$2"; COMMIT="$3"
CANDIDATE="$AUDIT/candidate"
STATE="$HOME/.local/state/masqelec/gaming-manager"
[[ "$(git -C "$CANDIDATE" rev-parse HEAD)" == "$COMMIT" ]]
[[ "$(git -C "$CLOUD" symbolic-ref --short HEAD)" == 21 ]]
git -C "$CLOUD" diff --quiet
git -C "$CLOUD" diff --cached --quiet
git -C "$CLOUD" merge-base --is-ancestor HEAD "$COMMIT"
git -C "$CLOUD" merge-base --is-ancestor "$COMMIT" origin/21
if pgrep -u "$UID" -f '[g]aming_manager_desktop.py' >/dev/null; then
    echo "HOLD: cierra Gaming Manager antes de integrar"; exit 2
fi
export PYTHONPATH="$CANDIDATE/tools:$CANDIDATE/service.cloud.masqelec:$CANDIDATE/tests"
python3 - "$STATE" "$AUDIT" <<'PY'
import hashlib,json,sys,sqlite3
from pathlib import Path
from gaming_manager_import_flow import load_library
from gaming_manager_workspace import read
s,a=map(Path,sys.argv[1:])
p=read(s); l=load_library(p)
assert len(l.games)==3491,"GAME_COUNT_CHANGED"
assert "gc-ad2a618c077dfc0c78e4b189167d1b50" in l.games,"GALAXY_MISSING"
assert any(v=="roms/psp/Ape Escape (Europe) (En,Fr,De,Es,It).iso" for v in l.resolver.values()),"APE_ESCAPE_MISSING"
assert l.manifest["revision"]==18,"LOCAL_REVISION_CHANGED"
from gaming_ubuntu_stage import validate_baseline
assert validate_baseline(l.baseline,l.public)[0]["revision"]==17,"BASELINE_CHANGED"
files=[s/"active-library.json",Path(p["database"])]
with sqlite3.connect(Path(p["database"]).as_uri()+"?mode=ro",uri=True) as db:
    assert db.execute("PRAGMA quick_check").fetchone()==("ok",)
for root in sorted(s.glob("job-*")):
    row=root/"job.json"
    if not row.is_file():continue
    j=json.loads(row.read_bytes())
    assert j["status"] not in {"RUNNING","QUEUED"},"HOLD_TASKS_ACTIVE"
    files.append(row)
    if j["action"] in {"plan","import","seal"}:
        for name in ("plan.json","result/plan.json","result/report.json"):
            f=root/name
            if f.is_file():files.append(f)
        if j["action"]=="seal" and j["status"]=="DONE":
            r=root/"result/report.json"
            if r.is_file():
                report=json.loads(r.read_bytes())
                if report.get("signed") is True:
                    import subprocess
                    subprocess.run(["git","-C",p["dist"],"cat-file","-e",report["commit"]+"^{commit}"],check=True)
with (a/"preservation.sha256").open("w") as out:
    for f in files:
        with f.open("rb") as stream:out.write(hashlib.file_digest(stream,"sha256").hexdigest()+"  "+str(f)+"\n")
print("ACTIVE_LIBRARY=PASS; GAMES=3491; GALAXY=PASS; APE_ESCAPE=PASS")
PY
findmnt -M "$HOME/GamingCloud" -n -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.before"
systemctl show gaming-cloud.service -p ActiveState -p MainPID -p NRestarts > "$AUDIT/rclone.before"
preserved() {
    sha256sum --quiet -c "$AUDIT/preservation.sha256"
    findmnt -M "$HOME/GamingCloud" -n -o ID,SOURCE,FSTYPE,OPTIONS > "$AUDIT/mount.after"
    cmp "$AUDIT/mount.before" "$AUDIT/mount.after"
    systemctl show gaming-cloud.service -p ActiveState -p MainPID -p NRestarts > "$AUDIT/rclone.after"
    cmp "$AUDIT/rclone.before" "$AUDIT/rclone.after"
}
echo "===== REGRESIONES ====="
python3 -m unittest -v test_gm_r11_fix3_flow test_gm_r11_fix2_import test_gm_r10_rclone test_gaming_import_transfer test_gaming_remote_qualification test_r26_gaming_manager_operations.OperationsTests.test_no_scrape_of_existing_inventory_even_if_database_is_empty test_r26_gaming_manager_operations.OperationsTests.test_edit_preserves_resource_and_revision_and_media test_gm_r11_premium > "$AUDIT/tests.log" 2>&1 || { tail -60 "$AUDIT/tests.log"; exit 2; }
tail -6 "$AUDIT/tests.log"
preserved
git -C "$CLOUD" merge --ff-only "$COMMIT"
# Only the persistent Manager worker needs to reload the new queue grammar.
systemctl --user restart masqelec-gaming-manager.service
systemctl --user is-active --quiet masqelec-gaming-manager.service
preserved
echo "GM_R11_FIX3=PASS"
echo "INSTALLED_COMMIT=$(git -C "$CLOUD" rev-parse HEAD)"
echo "GAMINGCLOUD_RESTARTED=NO; IMPORT=NO; PROVIDER_REQUESTS=0; SIGNING=NO; CATALOG_PUBLICATION=NO"
echo "AUDIT_PATH=$AUDIT"
