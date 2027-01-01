#!/usr/bin/env bash
# Offline synthetic validation. Nothing is imported into live Manager state.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ZIP="$(realpath -e "$1")"
export GM_E6_FIXTURES="$ZIP"
export PYTHONPATH="$ROOT/tools:$ROOT/service.cloud.masqelec:$ROOT/tests"
export PYTHONDONTWRITEBYTECODE=1
cd "$ROOT"
python3 -m unittest -v \
  test_gm_r09_e6_a4 test_gaming_runtime_evidence test_gaming_runtime_evidence_export \
  test_r01_o12_d_interop test_r01_o13 test_gm_r07_port_evidence_release \
  test_gm_r07_port_profiler test_gm_r07_port_simulator test_gm_r08_port_tasks \
  test_gm_r08_e5_synthetic test_gm_r08_e2_lan test_gaming_squashfs_predictive test_gaming_squashfs_verity
echo GM_R09_E6_A4_OFFLINE=PASS
echo 'REAL_TRANSPORT=HOLD; INSTRUMENTATION_ENABLED=NO; PHYSICAL_VALIDATION=HOLD; CATALOG_PUBLICATION=NO'
