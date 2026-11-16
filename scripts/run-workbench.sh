#!/usr/bin/env bash
# Start the FastAPI workbench (serves the prebuilt UI at /app/).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PORT="${PORT:-8000}"
HOST="${HOST:-127.0.0.1}"

if [ ! -x .venv/bin/python ]; then
  echo "缺少 .venv：先执行 bash scripts/setup-macos.sh" >&2
  exit 1
fi

exec .venv/bin/python -m uvicorn backend.main:app --host "$HOST" --port "$PORT"
