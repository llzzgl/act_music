#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

PORT="${PORT:-8001}"
HOST="${HOST:-127.0.0.1}"
INVITE_CODE="${INVITE_CODE:-BETA2026}"
MIDI_DB_PATH="${MIDI_DB_PATH:-storage/app/midi_auth_test.sqlite3}"
COOKIE_SECURE="${COOKIE_SECURE:-true}"
TUNNEL_PROTOCOL="${TUNNEL_PROTOCOL:-http2}"
UVICORN_BIN="${UVICORN_BIN:-/Users/mac/miniforge3/envs/midi/bin/uvicorn}"

if command -v cloudflared >/dev/null 2>&1; then
  CLOUDFLARED_BIN="$(command -v cloudflared)"
elif [[ -x "/tmp/cloudflared_bin/cloudflared" ]]; then
  CLOUDFLARED_BIN="/tmp/cloudflared_bin/cloudflared"
else
  echo "未找到 cloudflared，请先执行: brew install cloudflared" >&2
  exit 1
fi

if [[ ! -x "$UVICORN_BIN" ]]; then
  echo "未找到 uvicorn: $UVICORN_BIN" >&2
  exit 1
fi

TARGET_URL="http://${HOST}:${PORT}"

cleanup() {
  if [[ -n "${BACKEND_PID:-}" ]]; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "启动多用户认证后端 (${TARGET_URL}, DB=${MIDI_DB_PATH}, COOKIE_SECURE=${COOKIE_SECURE})..."
AUTH_REQUIRED=true \
ALLOW_REGISTRATION=true \
INVITE_CODE="$INVITE_CODE" \
COOKIE_SECURE="$COOKIE_SECURE" \
MIDI_DB_PATH="$MIDI_DB_PATH" \
"$UVICORN_BIN" backend.main:app --host "$HOST" --port "$PORT" &
BACKEND_PID=$!

sleep 2
if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
  echo "后端启动失败，请检查端口 ${PORT} 是否已被占用。" >&2
  exit 1
fi

echo "启动 Cloudflare Quick Tunnel (protocol=${TUNNEL_PROTOCOL}) -> ${TARGET_URL} ..."
echo "按 Ctrl+C 可同时停止隧道与后端服务。"
exec "$CLOUDFLARED_BIN" tunnel --no-autoupdate --protocol "$TUNNEL_PROTOCOL" --url "$TARGET_URL"
