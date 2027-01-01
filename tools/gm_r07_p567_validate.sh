#!/usr/bin/env bash
# Synthetic tests only: isolated audit directory; no production keys or signatures.
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE="$(cd "$(dirname "$0")/.." && pwd)"
AUDIT="$(realpath "${1:?Existing private audit directory}")"
[[ -d "$AUDIT" && ! -L "$AUDIT" && "$(stat -c '%a:%u' "$AUDIT")" == "700:$(id -u)" ]]
for name in p5-tests.log p6-tests.log p7-tests.log p567-tests.log evidence-lab review-a.json review-b.json; do
    [[ ! -e "$AUDIT/$name" && ! -L "$AUDIT/$name" ]]
done
export PYTHONPATH="$HERE/tools:$HERE/service.cloud.masqelec:$HERE/tests"
bash "$HERE/tools/gm_r07_p4_validate.sh" "$AUDIT"
for phase in 5 6 7; do
    python3 -m unittest -v "test_gm_r07_port_evidence_release.P$phase" 2>&1 | tee "$AUDIT/p$phase-tests.log"
    echo "GM_R07_P$phase=PASS"
done
python3 -m unittest -v test_gaming_runtime_evidence test_gaming_runtime_evidence_export \
    test_gaming_squashfs_predictive test_gm_r07_port_evidence_release 2>&1 | tee "$AUDIT/p567-tests.log"
mkdir -m 700 "$AUDIT/evidence-lab"
python3 - "$AUDIT" "$HERE" <<'PY'
import sys
from pathlib import Path
from lib import native_port_manifest as native
from lib import gaming_runtime_evidence_export as ex
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as pr

audit,here=map(Path,sys.argv[1:])
# Public, synthetic Cloud test vector; never a production credential.
key={"producer_id":"fixture-master","key_id":"fixture-key-v1","key_hex":bytes(range(32)).hex()}
raw=(here/"tests/fixtures/gaming_runtime_evidence_export_v1.json").read_bytes()
eid,body=ex.verify(raw,key)
keys=pe.credentials_map([key])
pins=[{"producer_id":key["producer_id"],"identity":pe.binding(body["report"])}]
store=audit/"evidence-lab"
assert pe.import_report(store,raw,keys,pins)["status"]=="IMPORTED"
assert pe.import_report(store,raw,keys,pins)["status"]=="EXISTS"
# Reuse actual synthetic P4 image/verity build; this is NOT a signed catalogue.
port=native.decode((audit/"port.json").read_bytes())
base=native.decode((audit/"profile-a.json").read_bytes())["descriptor_draft"]
context={"generation":"a"*64,"manifest_digest":"b"*64,"descriptor_sha256":"c"*64,
         "game_id":"gc-"+"a"*32,"catalog_parent":"1"*40}
for side in ("a","b"):
    result=pr.prepare(store,port,base,context,keys,pins)
    assert result["descriptor_draft"]==base and result["changed_targets"]==[]
    assert result["incremental"]["status"]=="HOLD"
    assert not any(result[k] for k in ("validated","eligible_for_signing","signed","published"))
    (audit/f"review-{side}.json").write_bytes(native.canonical(result))
print("GM_R07_P567_REAL_SYNTHETIC_BUNDLE=PASS")
PY
cmp "$AUDIT/review-a.json" "$AUDIT/review-b.json"
sha256sum "$AUDIT/review-a.json" "$AUDIT/review-b.json"
echo 'GM_R07_P567=PASS'
echo 'CATALOG_PUBLICATION=NO; GALAXY_REBUILD=NO; SIGNING=NO; PRODUCTION_KEYS=NO; MOUNT_MODIFIED=NO'
echo "AUDIT_PATH=$AUDIT"
