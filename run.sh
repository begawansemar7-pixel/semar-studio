#!/usr/bin/env sh
# Start SEMAR Studio on http://127.0.0.1:8080 (set HOST=0.0.0.0 to open it to your network).
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/uvicorn app.main:app --host "${HOST:-127.0.0.1}" --port "${PORT:-8080}"
