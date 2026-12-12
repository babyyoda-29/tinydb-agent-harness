#!/usr/bin/env bash
# Correctness gate: pristine upstream tests + differential fuzzing vs original.
# Usage: devtools/check.sh [--deep]
source "$(dirname "$0")/_env.sh"
SEEDS=0-19; NOPS=200
if [ "${1:-}" = "--deep" ]; then SEEDS=0-99; NOPS=300; fi
status=0
echo "== original test suite (pristine copy in devtools/upstream_tests)"
out="$(PYTHONPATH="$ROOT" "$PY" -m pytest -q -p no:cacheprovider -c devtools/pytest.ini \
    --rootdir "$ROOT/devtools" devtools/upstream_tests 2>&1)" || status=1
echo "$out" | tail -15
echo "== differential fuzzing vs original (seeds $SEEDS, $NOPS ops, json+memory)"
"$PY" devtools/difftest.py --candidate "$ROOT" --seeds "$SEEDS" --n-ops "$NOPS" || status=1
if [ $status -eq 0 ]; then echo "CHECK: PASS"; else echo "CHECK: FAIL"; fi
exit $status
