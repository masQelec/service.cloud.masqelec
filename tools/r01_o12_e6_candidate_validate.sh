#!/usr/bin/env bash
# One offline validation; no real ledger, service, game or network access.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ZIP="$(realpath -e "$1")"
echo 'f395e0eb02ec3c731b2b7a5d20ff84088f604bd232ecfb5b4eca0d9198bead27  '"$ZIP" | sha256sum -c -
export GM_E6_FIXTURES="$ZIP"
export PYTHONPATH="$ROOT/tools:$ROOT/service.cloud.masqelec:$ROOT/tests"
export PYTHONDONTWRITEBYTECODE=1
cd "$ROOT"
python3 -m unittest -q test_r01_o12_e6g_native_editorial test_r01_o12_e6_a5 test_r01_o12_e6_physical_prep test_r01_o12_e6_fix2 test_r01_o12_e6_platform test_gm_r09_e6_a4 \
  test_gaming_runtime_evidence test_gaming_runtime_evidence_export test_gaming_runtime_observations \
  test_r01_o12_d_interop test_r01_o13 test_gm_r07_port_evidence_release \
  test_gm_r07_port_profiler test_gm_r07_port_simulator test_gm_r08_port_tasks \
  test_gm_r08_e5_synthetic test_gm_r08_e2_lan test_gaming_squashfs_predictive test_gaming_squashfs_verity \
  test_gaming_squashfs_adaptive test_gaming_squashfs_foundation test_gaming_squashfs_runtime \
  test_gaming_squashfs_session test_gaming_squashfs_volume
echo R01_O12_E6_OFFLINE_CANDIDATE=PASS
echo 'REAL_TRANSPORT=HOLD; INSTRUMENTATION_ENABLED=NO; PHYSICAL_VALIDATION=HOLD; CATALOG_PUBLICATION=NO'
