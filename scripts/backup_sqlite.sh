#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

DB_PATH="${MIDI_DB_PATH:-storage/app/midi_auth_test.sqlite3}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
BACKUP_ASSETS="${BACKUP_ASSETS:-true}"
ASSETS_SRC="${ASSETS_SRC:-storage/app/assets}"
ASSETS_MIRROR="${ASSETS_MIRROR:-${BACKUP_DIR}/assets_mirror}"
CLEAN_WORKTMP="${CLEAN_WORKTMP:-true}"
CLEAN_WORKTMP_DAYS="${CLEAN_WORKTMP_DAYS:-7}"
WORKTMP_DIR="${WORKTMP_DIR:-storage/worktmp}"
LOG_MAX_BYTES="${LOG_MAX_BYTES:-5242880}"
PYTHON_BIN="${PYTHON_BIN:-/Users/mac/miniforge3/envs/midi/bin/python}"

if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

if [[ ! -f "$DB_PATH" ]]; then
  echo "数据库文件不存在: $DB_PATH" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

BASE_NAME="$(basename "$DB_PATH" .sqlite3)"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
TMP_BACKUP="${BACKUP_DIR}/${BASE_NAME}_${TIMESTAMP}.sqlite3"
FINAL_BACKUP="${TMP_BACKUP}.gz"

# 1. SQLite online hot backup + integrity check + gzip compression.
"$PYTHON_BIN" - "$DB_PATH" "$TMP_BACKUP" <<'EOF'
import sqlite3, sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=30.0)
dst = sqlite3.connect(dst_path)
try:
    with dst:
        src.backup(dst)
    status = dst.execute("PRAGMA integrity_check").fetchone()
    if not status or status[0] != "ok":
        raise RuntimeError(f"backup integrity check failed: {status}")
finally:
    dst.close()
    src.close()
EOF

gzip -f "$TMP_BACKUP"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] SQLite 备份完成: $FINAL_BACKUP"

# Rotate SQLite backups older than KEEP_DAYS (default 14 days).
if [[ "$KEEP_DAYS" -gt 0 ]]; then
  find "$BACKUP_DIR" -maxdepth 1 -type f -name "${BASE_NAME}_*.sqlite3.gz" -mtime +"$KEEP_DAYS" -delete
fi

# 2. Incremental mirror of storage/app/assets/ (no --delete so deleted assets remain recoverable).
if [[ "$BACKUP_ASSETS" == "true" && -d "$ASSETS_SRC" ]]; then
  mkdir -p "$ASSETS_MIRROR"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a "${ASSETS_SRC}/" "${ASSETS_MIRROR}/"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] assets 增量镜像完成: ${ASSETS_MIRROR}"
  else
    cp -Rn "${ASSETS_SRC}/." "${ASSETS_MIRROR}/" 2>/dev/null || true
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] 未检测到 rsync，已使用 cp -Rn 完成增量复制: ${ASSETS_MIRROR}"
  fi
fi

# 3. Clean stale temporary files inside storage/worktmp/ only (default > 7 days).
if [[ "$CLEAN_WORKTMP" == "true" && -d "$WORKTMP_DIR" && "$CLEAN_WORKTMP_DAYS" -gt 0 ]]; then
  removed_files="$(find "$WORKTMP_DIR" -mindepth 1 -type f -mtime +"$CLEAN_WORKTMP_DAYS" -print -delete | wc -l | tr -d ' ')"
  find "$WORKTMP_DIR" -mindepth 1 -type d -empty -delete 2>/dev/null || true
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] worktmp 清理完成（>${CLEAN_WORKTMP_DAYS}天，删除 ${removed_files} 个文件）"
fi

# 4. Keep backup.log bounded (default 5 MB).
LOG_FILE="${BACKUP_DIR}/backup.log"
if [[ -f "$LOG_FILE" ]]; then
  log_size="$(wc -c < "$LOG_FILE" | tr -d ' ')"
  if [[ "$log_size" -gt "$LOG_MAX_BYTES" ]]; then
    tail -n 500 "$LOG_FILE" > "${LOG_FILE}.tmp" && mv "${LOG_FILE}.tmp" "$LOG_FILE"
  fi
fi
