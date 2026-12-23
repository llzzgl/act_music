"""Runtime configuration for multi-user authentication, quotas, and beta deployment."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class AuthConfig:
    auth_required: bool
    allow_registration: bool
    invite_code: str
    session_ttl_hours: int
    cookie_name: str
    cookie_secure: bool
    daily_recognition_quota: int
    daily_arrangement_quota: int
    max_upload_mb: int

    @classmethod
    def from_env(cls) -> "AuthConfig":
        return cls(
            auth_required=_env_bool("AUTH_REQUIRED", False),
            allow_registration=_env_bool("ALLOW_REGISTRATION", True),
            invite_code=os.environ.get("INVITE_CODE", "").strip(),
            session_ttl_hours=max(1, _env_int("SESSION_TTL_HOURS", 24 * 7)),
            cookie_name=os.environ.get("SESSION_COOKIE_NAME", "ai_piano_session").strip()
            or "ai_piano_session",
            cookie_secure=_env_bool("COOKIE_SECURE", False),
            daily_recognition_quota=max(0, _env_int("DAILY_RECOGNITION_QUOTA", 30)),
            daily_arrangement_quota=max(0, _env_int("DAILY_ARRANGEMENT_QUOTA", 60)),
            max_upload_mb=max(1, _env_int("MAX_UPLOAD_MB", 20)),
        )
