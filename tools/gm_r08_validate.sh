#!/usr/bin/env bash
# Read existing synthetic P567 bundle; no build, production keys, mount or service changes.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Private audit directory}")"
P567="$(realpath "${2:?Previous successful P567 audit}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
[[ -d "$P567" && "$P567" != "$AUDIT" ]]
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
for name in r08-tests.log r08-queue profile-a.json profile-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
# Real planner is optional; do not start a graphical test without its fixture.
if [[ -f "$HOME/GitHub/skyscraper/tools/gamingcloud-planner.py" ]]; then
    export R26_SKYSCRAPER_PLANNER="$HOME/GitHub/skyscraper/tools/gamingcloud-planner.py"
else
    unset DISPLAY
fi
python3 -m unittest -v test_gm_r08_port_tasks test_gm_r07_port_evidence_release test_r01_o12_d_interop \
    test_gm_r06_desktop test_r26_gaming_manager_desktop 2>&1 | tee "$AUDIT/r08-tests.log"
python3 - "$AUDIT" "$P567" "${3:-}" <<'PY'
import os,sys,time
from pathlib import Path
from lib import native_port_manifest as native
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_catalog as c
from gaming_manager_queue import PersistentJobs
from gaming_manager_desktop_model import Jobs
import gaming_manager_port_tasks as tasks

audit,p567=map(Path,sys.argv[1:3])
state=audit/"r08-queue"
gui=PersistentJobs(state)
worker=Jobs(state,persistent=True)
def run(action,request):
    jid=gui.submit(action,{"request":request})
    deadline=time.monotonic()+2400
    while time.monotonic()<deadline:
        worker.tick();gui.tick()
        if gui.rows[jid]["status"] in {"DONE","FAILED","CANCELLED"}:
            break
        time.sleep(.05)
    assert gui.rows[jid]["status"]=="DONE",gui.log(jid)
    out=c.decode((gui.result(jid)/"report.json").read_bytes())
    assert all(out[k] is False for k in ("signed","published","validated","image_rebuilt","catalog_modified"))
    return out
try:
    req=tasks.profile_request(p567/"port.json",p567/"synthetic-a",100000000)
    for side in ("a","b"):
        out=run("port-profile",req)
        (audit/f"profile-{side}.json").write_bytes(native.canonical(out))
    assert (audit/"profile-a.json").read_bytes()==(audit/"profile-b.json").read_bytes()
    print("GM_R08_A_REAL_QUEUE=PASS")
    # Exercise the exact D verifier with existing synthetic image/tree; no rebuild.
    descriptor=out["result"]["profile"]["descriptor_draft"]
    proof=tasks.verify_files(p567/"synthetic-a/game.squashfs",p567/"synthetic-a/hash.verity",descriptor)
    assert proof["verity_verify"]=="PASS"
    print("GM_R08_D_SYNTHETIC_VERITY=PASS")
    if sys.argv[3]:
        config=ex.decode(ex.private_read(Path(sys.argv[3]),tasks.MAX_REQUEST),tasks.MAX_REQUEST)
        result=run("port-galaxy-check",tasks.pinned_request("port-galaxy-check",config))
        assert result["result"]["status"]=="LOCAL_INTEGRITY_PASS"
        print("GM_R08_D_GALAXY_LOCAL_INTEGRITY=PASS")
    else:
        print("GM_R08_D_GALAXY_LOCAL_INTEGRITY=HOLD_INPUTS")
    assert not (state/"active-library.json").exists()
finally:
    worker.close()
print("GM_R08_ABC=PASS_LAB")
print("PHYSICAL_VALIDATION=HOLD")
PY
sha256sum "$AUDIT/profile-a.json" "$AUDIT/profile-b.json"
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; PRODUCTION_KEYS=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
