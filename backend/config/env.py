"""Lightweight .env loader and Gemini OMR configuration helpers."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_project_env(env_path: str | Path | None = None) -> Path | None:
    """Load key=value pairs from ``.env`` into ``os.environ`` (without overwriting)."""
    target = Path(env_path) if env_path is not None else PROJECT_ROOT / ".env"
    if not target.is_file():
        return None
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and (
            (value[0] == '"' and value[-1] == '"')
            or (value[0] == "'" and value[-1] == "'")
        ):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
    return target


def get_gemini_api_key() -> str:
    """Return the configured Google AI Studio / Gemini API key, or empty string."""
    load_project_env()
    return (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )


def get_gemini_omr_model() -> str:
    """Return the Gemini model ID used for jianpu OMR."""
    load_project_env()
    model = os.environ.get("GEMINI_OMR_MODEL", "").strip()
    return model or "gemini-2.5-flash"


def is_gemini_omr_enabled() -> bool:
    """Return True when Gemini OMR is enabled and an API key is present."""
    load_project_env()
    flag = os.environ.get("GEMINI_OMR_ENABLED", "auto").strip().lower()
    if flag in {"0", "false", "no", "off", "disabled"}:
        return False
    return bool(get_gemini_api_key())
