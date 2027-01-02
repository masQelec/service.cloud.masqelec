#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
bash "$ROOT/tools/r01_o12_e6_candidate_validate.sh" "$1"
export PYTHONPATH="$ROOT/service.cloud.masqelec/tools:$ROOT/tools:$ROOT/service.cloud.masqelec:$ROOT/tests"
export PYTHONDONTWRITEBYTECODE=1
python3 -m unittest -q test_r01_o12_e7_cache_policy
echo R01_O12_E7_SOURCE_CANDIDATE=PASS
echo 'PHYSICAL_VALIDATION=HOLD; REAL_TRANSPORT=HOLD; PUBLICATION=NO'
