#!/usr/bin/env bash
source "$(dirname "$0")/_env.sh"
exec "$PY" devtools/stop_gate.py
