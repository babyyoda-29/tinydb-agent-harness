#!/usr/bin/env bash
# Dev benchmark vs original. Usage: devtools/bench.sh [--only a,b] [--repeats N]
source "$(dirname "$0")/_env.sh"
exec "$PY" devtools/bench.py --candidate "$ROOT" --workloads devtools/workloads_dev.py --repeats 3 "$@"
