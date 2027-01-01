#!/usr/bin/env bash
# Full tests from an exact already-fetched revision, no service/mount changes.
set -euo pipefail
umask 077
cd "$(git rev-parse --show-toplevel)"
REV="${1:?pass exact R01-O4 commit SHA}"
[[ "$REV" =~ ^[0-9a-f]{40}$ ]]
test "$(git rev-parse "$REV^{commit}")" = "$REV"
git merge-base --is-ancestor "$REV" origin/21
HOST_PYTHON="${HOST_PYTHON:-/usr/bin/python3}"
test -x "$HOST_PYTHON"
WORK="$(mktemp -d "$HOME/squashfs-r01-o4.XXXXXX")"
mkdir -p "$WORK/source"
git archive "$REV" | tar -xf - -C "$WORK/source"
echo "REVISION=$REV"
echo "WORK=$WORK"
(
    cd "$WORK/source"
    unset LD_LIBRARY_PATH LD_PRELOAD OPENSSL_CONF OPENSSL_MODULES
    export PYTHONPATH="$PWD/service.cloud.masqelec:$PWD/tools:$PWD/tests:$PWD"
    "$HOST_PYTHON" --version
    /usr/bin/openssl version
    "$HOST_PYTHON" -m compileall -q service.cloud.masqelec/lib service.cloud.masqelec/tools
    "$HOST_PYTHON" -m unittest discover -s tests -p 'test_*.py'
) 2>&1 | tee "$WORK/regression.log"
systemctl is-active gaming-cloud.service
echo "R01_O4_UBUNTU_FULL=PASS"
echo "LOG=$WORK/regression.log"
echo "PRODUCTION=HOLD"
