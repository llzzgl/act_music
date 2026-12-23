"""Password hashing, session token helpers, and FastAPI auth dependencies."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request

from backend.config.auth_config import AuthConfig
from backend.storage.db import Store

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash a plaintext password using stdlib scrypt with a random 16-byte salt."""
    if len(password) < 6:
        raise ValueError("password must be at least 6 characters")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    try:
        algo, n_s, r_s, p_s, salt_hex, dk_hex = stored_hash.split("$")
        if algo != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_session_token(request: Request, config: AuthConfig) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if bearer:
            return bearer
    cookie_token = request.cookies.get(config.cookie_name)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()
    return None


def get_auth_config(request: Request) -> AuthConfig:
    cfg = getattr(request.app.state, "auth_config", None)
    if isinstance(cfg, AuthConfig):
        return cfg
    return AuthConfig.from_env()


def get_optional_user(request: Request) -> dict[str, Any] | None:
    """Return the authenticated user dict if a valid session exists, else None."""
    store: Store = request.app.state.store
    cfg = get_auth_config(request)
    token = extract_session_token(request, cfg)
    if not token:
        return None
    token_hash = hash_session_token(token)
    return store.get_user_by_session_hash(token_hash)


def get_active_user(request: Request) -> dict[str, Any] | None:
    """Enforce authentication when AUTH_REQUIRED is enabled; return user or None."""
    cfg = get_auth_config(request)
    user = get_optional_user(request)
    if user is not None:
        return user
    if cfg.auth_required:
        raise HTTPException(status_code=401, detail="请先登录")
    return None


def require_user(request: Request) -> dict[str, Any]:
    user = get_optional_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


AuthConfigDep = Annotated[AuthConfig, Depends(get_auth_config)]
ActiveUserDep = Annotated[dict[str, Any] | None, Depends(get_active_user)]
RequiredUserDep = Annotated[dict[str, Any], Depends(require_user)]


def public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row["email"],
        "username": row["username"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
    }
