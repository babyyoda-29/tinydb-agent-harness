#!/usr/bin/env bash
# cProfile one dev workload on the current code. Usage: devtools/profile.sh WORKLOAD [N_LINES]
source "$(dirname "$0")/_env.sh"
exec "$PY" -I devtools/profile_workload.py "$ROOT" devtools/workloads_dev.py "${1:?workload name}" "${2:-25}"
