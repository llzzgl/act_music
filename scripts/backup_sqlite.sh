#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

DB_PATH="${MIDI_DB_PATH:-storage/app/midi_auth_test.sqlite3}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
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

# Use SQLite's online backup API for a consistent hot backup while the server runs.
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
echo "备份完成: $FINAL_BACKUP"

# Prune backups older than KEEP_DAYS (default 14 days).
if [[ "$KEEP_DAYS" -gt 0 ]]; then
  find "$BACKUP_DIR" -maxdepth 1 -type f -name "${BASE_NAME}_*.sqlite3.gz" -mtime +"$KEEP_DAYS" -delete
fi
