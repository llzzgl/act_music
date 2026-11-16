#!/usr/bin/env bash
# One-shot setup for macOS.  Safe to re-run.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# The archive ships Git history but not the Windows-specific index; rebuild it
# once so `git status` is clean and future commits work normally.
if [ -d .git ] && [ ! -f .git/index ] && command -v git >/dev/null 2>&1; then
  echo "==> 重建 Git 索引"
  git reset --quiet
fi

PYTHON_BIN="${PYTHON:-python3.11}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "缺少 Python 3.11：brew install python@3.11" >&2
  exit 1
fi

echo "==> Python: $("$PYTHON_BIN" --version)"
if [ ! -d .venv ]; then
  "$PYTHON_BIN" -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip wheel

echo "==> 安装 Python 依赖（runtime + dev）"
python -m pip install -r backend/requirements.txt
python -m pip install -r backend/requirements-dev.txt

if command -v npm >/dev/null 2>&1; then
  echo "==> 安装前端依赖并构建（可跳过：frontend/dist 已预构建）"
  (cd frontend && npm ci --no-audit --no-fund && npm run build)
else
  echo "!! 未找到 npm：保留预构建 frontend/dist，仅后端可运行。"
  echo "   安装 Node 22 后执行：cd frontend && npm ci && npm run build"
fi

echo "==> 自检"
python - <<'PY'
import backend.main  # noqa: F401
import backend.music.pipeline  # noqa: F401
print("backend import ok")
PY

echo
echo "==> 完成。下一步："
echo "    source .venv/bin/activate"
echo "    python tools/check.py --render"
echo "    bash scripts/run-workbench.sh"
