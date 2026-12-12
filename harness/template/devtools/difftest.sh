#!/usr/bin/env bash
# Differential fuzzing only. Usage: devtools/difftest.sh --seeds 7 [--n-ops 200] [--storage json]
source "$(dirname "$0")/_env.sh"
exec "$PY" devtools/difftest.py --candidate "$ROOT" "$@"
