"""Authentication and quota status routes for the multi-user beta."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.auth import (
    AuthConfigDep,
    extract_session_token,
    generate_session_token,
    get_optional_user,
    hash_password,
    hash_session_token,
    public_user,
    verify_password,
)
from backend.storage.db import Store

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=6, max_length=128)
    username: str = Field(default="", max_length=64)
    invite_code: str = Field(default="", max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


def _session_response(
    store: Store,
    user: dict[str, Any],
    cfg: AuthConfigDep,
    request: Request,
    response: Response,
    *,
    token: str | None = None,
) -> dict[str, Any]:
    raw_token = token or generate_session_token()
    expires_dt = datetime.now(timezone.utc) + timedelta(hours=cfg.session_ttl_hours)
    expires_at = expires_dt.isoformat(timespec="seconds")
    if token is None:
        store.create_session(
            user["id"],
            hash_session_token(raw_token),
            expires_at=expires_at,
            user_agent=request.headers.get("User-Agent", ""),
        )
    response.set_cookie(
        key=cfg.cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=cfg.cookie_secure,
        max_age=cfg.session_ttl_hours * 3600,
        path="/",
    )
    return {
        "user": public_user(user),
        "token": raw_token,
        "expires_at": expires_at,
        "quota": _quota_snapshot(store, user["id"], cfg),
    }


def _quota_snapshot(store: Store, user_id: str, cfg: AuthConfigDep) -> dict[str, Any]:
    rec_used = store.count_usage_today(user_id, "recognition")
    arr_used = store.count_usage_today(user_id, "arrangement")
    return {
        "recognition_used_today": rec_used,
        "recognition_daily_limit": cfg.daily_recognition_quota,
        "arrangement_used_today": arr_used,
        "arrangement_daily_limit": cfg.daily_arrangement_quota,
    }


@router.get("/config")
def auth_config_public(cfg: AuthConfigDep) -> dict[str, Any]:
    """Return non-sensitive auth settings needed by the frontend login gate."""
    return {
        "auth_required": cfg.auth_required,
        "allow_registration": cfg.allow_registration,
        "invite_code_required": bool(cfg.invite_code),
    }


@router.post("/register", status_code=201)
def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    cfg: AuthConfigDep,
) -> dict[str, Any]:
    if not cfg.allow_registration:
        raise HTTPException(status_code=403, detail="当前已暂停公开注册")
    if cfg.invite_code and body.invite_code.strip() != cfg.invite_code:
        raise HTTPException(status_code=403, detail="邀请码无效")
    store: Store = request.app.state.store
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="请输入有效的邮箱地址")
    if store.get_user_by_email(email) is not None:
        raise HTTPException(status_code=409, detail="该邮箱已注册")
    try:
        pw_hash = hash_password(body.password)
        user = store.create_user(email, pw_hash, username=body.username)
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _session_response(store, user, cfg, request, response)


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    cfg: AuthConfigDep,
) -> dict[str, Any]:
    store: Store = request.app.state.store
    user = store.get_user_by_email(body.email)
    if user is None or not user.get("is_active") or not verify_password(
        body.password, user["password_hash"]
    ):
        raise HTTPException(status_code=401, detail="邮箱或密码错误")
    store.delete_expired_sessions()
    return _session_response(store, user, cfg, request, response)


@router.post("/logout")
def logout(request: Request, response: Response, cfg: AuthConfigDep) -> dict[str, Any]:
    store: Store = request.app.state.store
    token = extract_session_token(request, cfg)
    if token:
        store.delete_session(hash_session_token(token))
    response.delete_cookie(key=cfg.cookie_name, path="/")
    return {"logged_out": True}


@router.get("/me")
def me(request: Request, cfg: AuthConfigDep) -> dict[str, Any]:
    store: Store = request.app.state.store
    user = get_optional_user(request)
    if user is None:
        if cfg.auth_required:
            raise HTTPException(status_code=401, detail="请先登录")
        return {
            "authenticated": False,
            "auth_required": False,
            "user": None,
            "quota": None,
        }
    return {
        "authenticated": True,
        "auth_required": cfg.auth_required,
        "user": public_user(user),
        "quota": _quota_snapshot(store, user["id"], cfg),
    }
