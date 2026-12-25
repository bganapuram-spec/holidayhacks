#!/bin/sh
# Opens the local interface. It is reachable only from this computer.
set -eu
cd "$(dirname "$0")"
(cd web && npm ci --silent && npm run --silent build)
echo "PatchGate is at http://127.0.0.1:8765  (Ctrl+C to stop)"
exec uv run python -m patchgate.server
