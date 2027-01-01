#!/usr/bin/env bash
# Offline candidate: synthetic files, disposable Git repositories and fixture key.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/tools:$ROOT/service.cloud.masqelec:$ROOT/tests"
export PYTHONDONTWRITEBYTECODE=1
cd "$ROOT"
python3 -m unittest -v test_gm_r10_rclone test_gaming_remote_qualification \
 test_gaming_import_transfer test_gaming_import test_r26_gaming_manager \
 test_r26_gaming_manager_operations test_r26_native_release test_gm_r01_mixed_manager \
 test_r26_n22_final_workspace test_gm_r01_c2_c2 test_gm_r01_c2_c4 \
 test_r26_n22.N22Tests.test_unsigned_cannot_publish \
 test_r26_n22.N22Tests.test_atomic_local_transaction_and_remote_race \
 test_r26_n22.N22Tests.test_command_publication_requires_approval
bash tools/r01_o12_e6_candidate_validate.sh "$1"
echo GM_R10_FIX1_OFFLINE=PASS
echo 'CATALOG_PUBLICATION=NO; SERVICES_RESTARTED=NO; MOUNT_MODIFIED=NO'
