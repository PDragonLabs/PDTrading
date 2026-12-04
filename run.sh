#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8787}"
if command -v python3 >/dev/null 2>&1; then
  exec python3 server.py --port "$PORT"
elif command -v node >/dev/null 2>&1; then
  exec node server.js --port "$PORT"
else
  echo "Need Python 3 or Node 18+ to run the PDragonLabs Trading Desk."
  exit 1
fi
