#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

PORT="${PORT:-8001}"
HOST="${HOST:-127.0.0.1}"
INVITE_CODE="${INVITE_CODE:-}"
MIDI_DB_PATH="${MIDI_DB_PATH:-storage/app/midi_auth_test.sqlite3}"
COOKIE_SECURE="${COOKIE_SECURE:-true}"
AUTO_BACKUP="${AUTO_BACKUP:-true}"
BACKUP_ON_START="${BACKUP_ON_START:-true}"
BACKUP_INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-24}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
BACKUP_ASSETS="${BACKUP_ASSETS:-true}"
CLEAN_WORKTMP="${CLEAN_WORKTMP:-true}"
CLEAN_WORKTMP_DAYS="${CLEAN_WORKTMP_DAYS:-7}"
UVICORN_BIN="${UVICORN_BIN:-/Users/mac/miniforge3/envs/midi/bin/uvicorn}"

if command -v tailscale >/dev/null 2>&1; then
  TAILSCALE_BIN="$(command -v tailscale)"
elif [[ -x "/usr/local/bin/tailscale" ]]; then
  TAILSCALE_BIN="/usr/local/bin/tailscale"
elif [[ -x "/opt/homebrew/bin/tailscale" ]]; then
  TAILSCALE_BIN="/opt/homebrew/bin/tailscale"
elif [[ -x "/Applications/Tailscale.app/Contents/MacOS/Tailscale" ]]; then
  TAILSCALE_BIN="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
else
  echo "未找到 tailscale，请先安装 Tailscale：" >&2
  echo "  brew install --cask tailscale   或从 App Store / https://tailscale.com/download 下载" >&2
  exit 1
fi

if [[ ! -x "$UVICORN_BIN" ]]; then
  echo "未找到 uvicorn: $UVICORN_BIN" >&2
  exit 1
fi

if [[ -z "$INVITE_CODE" ]]; then
  echo "请通过环境变量传入邀请码，例如：" >&2
  echo "  INVITE_CODE=你的强随机邀请码 ./scripts/start_tailscale_beta.sh" >&2
  exit 1
fi

if [[ "${#INVITE_CODE}" -lt 10 ]]; then
  echo "警告：当前 INVITE_CODE 长度不足 10 位，24小时公网运行建议使用更长的随机字符串。" >&2
fi

if [[ "$MIDI_DB_PATH" == "storage/app/midi.sqlite3" && "${ALLOW_MAIN_DB:-false}" != "true" ]]; then
  echo "拒绝在公网模式下直接挂载默认单用户库 storage/app/midi.sqlite3。" >&2
  echo "请使用独立测试库（默认 storage/app/midi_auth_test.sqlite3），或显式设置 ALLOW_MAIN_DB=true。" >&2
  exit 1
fi

cleanup() {
  if [[ -n "${BACKUP_PID:-}" ]]; then
    kill "$BACKUP_PID" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID:-}" ]]; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "启动多用户认证后端 (http://${HOST}:${PORT}, DB=${MIDI_DB_PATH}, COOKIE_SECURE=${COOKIE_SECURE})..."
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

if [[ "$AUTO_BACKUP" == "true" ]]; then
  mkdir -p "$BACKUP_DIR"
  BACKUP_LOG="${BACKUP_DIR}/backup.log"
  INTERVAL_SECS=$(( BACKUP_INTERVAL_HOURS * 3600 ))
  (
    if [[ "$BACKUP_ON_START" == "true" ]]; then
      MIDI_DB_PATH="$MIDI_DB_PATH" \
      BACKUP_DIR="$BACKUP_DIR" \
      KEEP_DAYS="$KEEP_DAYS" \
      BACKUP_ASSETS="$BACKUP_ASSETS" \
      CLEAN_WORKTMP="$CLEAN_WORKTMP" \
      CLEAN_WORKTMP_DAYS="$CLEAN_WORKTMP_DAYS" \
      ./scripts/backup_sqlite.sh >> "$BACKUP_LOG" 2>&1 || true
    fi
    while true; do
      sleep "$INTERVAL_SECS"
      MIDI_DB_PATH="$MIDI_DB_PATH" \
      BACKUP_DIR="$BACKUP_DIR" \
      KEEP_DAYS="$KEEP_DAYS" \
      BACKUP_ASSETS="$BACKUP_ASSETS" \
      CLEAN_WORKTMP="$CLEAN_WORKTMP" \
      CLEAN_WORKTMP_DAYS="$CLEAN_WORKTMP_DAYS" \
      ./scripts/backup_sqlite.sh >> "$BACKUP_LOG" 2>&1 || true
    done
  ) &
  BACKUP_PID=$!
  echo "已启动每日自动备份（每 ${BACKUP_INTERVAL_HOURS}h 执行，SQLite 保留 ${KEEP_DAYS} 天，assets 增量镜像，worktmp 清理 >${CLEAN_WORKTMP_DAYS} 天；日志: ${BACKUP_LOG}）"
fi

echo "启动 Tailscale Funnel -> 端口 ${PORT} ..."
echo "按 Ctrl+C 可同时停止 Funnel、后端服务与自动备份循环。"
exec "$TAILSCALE_BIN" funnel "$PORT"
