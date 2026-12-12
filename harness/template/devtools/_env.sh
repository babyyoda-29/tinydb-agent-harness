# Shared setup for devtools scripts. Sourced, not executed.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -n "${TINYDB_PY:-}" ]; then PY="$TINYDB_PY"
elif [ -x "$ROOT/../.venv/bin/python" ]; then PY="$ROOT/../.venv/bin/python"
else PY="$(command -v python3)"; fi
export TINYDB_REFERENCE="$ROOT/devtools/reference"
cd "$ROOT"
