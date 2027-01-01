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
assert l.manifest["revision"] in (18,19),"LOCAL_REVISION_CHANGED"
from gaming_ubuntu_stage import validate_baseline
from gaming_manager_publish import check_origin, remote_head
from gaming_manager_desktop_model import Library
published="41c2b592a81813ba386b1abee46a0847f191108d"
check_origin(p["dist"])
assert remote_head(p["dist"])==published,"PUBLISHED_REF_CHANGED"
remote=Library.load(p["dist"],published,p["public-key"])
assert remote.manifest["revision"]==18 and len(remote.games)==3491,"PUBLISHED_LIBRARY_CHANGED"
assert set(remote.games)==set(l.games) and remote.resolver==l.resolver,"IDENTITIES_CHANGED"
assert remote.games["gc-ad2a618c077dfc0c78e4b189167d1b50"]==l.games["gc-ad2a618c077dfc0c78e4b189167d1b50"],"GALAXY_CHANGED"
assert validate_baseline(l.baseline,l.public)[0]["revision"]==18,"BASELINE_CHANGED"
from collections import Counter
history=Counter(l.worker_state(g) for g in l.games)
print("HISTORICAL_STATES=",dict(history))
print("CURRENT_EDITORIAL=",dict(l.counts()))
print("HISTORICAL_INCOMPLETE_NOW_READY=",sum(l.worker_state(g)=="INCOMPLETE" and l.state(g)=="READY" for g in l.games))
for gid in l.select(state="INCOMPLETE"):
    print("MISSING=",l.games[gid]["title"],",".join(l.missing_editorial(gid)))
files=[s/"active-library.json",Path(p["database"])]
legacy=s/"editorial.sqlite3"
if legacy.is_file() and legacy.resolve()!=Path(p["database"]).resolve():files.append(legacy)
for dbpath in tuple(files[1:]):
    for suffix in ("-wal","-shm"):
        extra=Path(str(dbpath)+suffix)
        # Shared-memory lock metadata is transient, not database content.
        if suffix=="-wal" and extra.is_file():files.append(extra)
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
python3 -m unittest -v test_gm_r11_fix45 test_r26_gaming_manager_operations test_r26_n22 test_r26_gaming_manager test_gm_r01_mixed_manager test_gm_r11_fix3_flow test_gm_r01_c2_c2 test_r26_gaming_manager_desktop test_gm_r02_repair test_gm_r11_premium > "$AUDIT/tests.log" 2>&1 || { tail -60 "$AUDIT/tests.log"; exit 2; }
tail -6 "$AUDIT/tests.log"
preserved
git -C "$CLOUD" merge --ff-only "$COMMIT"
# Only the persistent Manager worker needs to reload the new queue grammar.
systemctl --user restart masqelec-gaming-manager.service
systemctl --user is-active --quiet masqelec-gaming-manager.service
preserved
PYTHONPATH="$CLOUD/tools:$CLOUD/service.cloud.masqelec" python3 - "$STATE" <<'PYEND'
import sys
from pathlib import Path
from gaming_manager_workspace import read
from gaming_manager_publish import remote_head
p=read(Path(sys.argv[1]))
assert remote_head(p["dist"])=="41c2b592a81813ba386b1abee46a0847f191108d"
print("PUBLISHED_REF_PRESERVED=PASS")
PYEND
echo "GM_R11_FIX45=PASS"
echo "INSTALLED_COMMIT=$(git -C "$CLOUD" rev-parse HEAD)"
echo "GAMINGCLOUD_RESTARTED=NO; IMPORT=NO; PROVIDER_REQUESTS=0; SIGNING=NO; CATALOG_PUBLICATION=NO"
echo "AUDIT_PATH=$AUDIT"
