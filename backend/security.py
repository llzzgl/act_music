"""Lightweight HTTP security hardening middleware for public-facing deployments."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import unquote

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, PlainTextResponse, Response

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STORAGE_ROOT = (PROJECT_ROOT / "storage").resolve()

# Exact prefixes (lowercased) commonly probed by internet-wide vulnerability scanners.
BLOCKED_PREFIXES = (
    "/.env",
    "/.git",
    "/.svn",
    "/.hg",
    "/.ssh",
    "/.aws",
    "/.vscode",
    "/.idea",
    "/.npmrc",
    "/.bash_history",
    "/.htaccess",
    "/.htpasswd",
    "/wp-admin",
    "/wp-login",
    "/wp-content",
    "/wp-includes",
    "/wordpress",
    "/phpinfo",
    "/phpmyadmin",
    "/actuator",
    "/terraform.tfstate",
    "/docker-compose",
    "/server.key",
    "/secrets.json",
    "/config.xml",
    "/config.php",
    "/backup.",
    "/dump.sql",
    "/database.sql",
    "/storage/logs",
    "/xmlrpc.php",
    "/cgi-bin/",
)

# Extensions never served by this FastAPI app outside /api/v1/*.
BLOCKED_SUFFIXES = (
    ".php",
    ".asp",
    ".aspx",
    ".jsp",
    ".sql",
    ".tfstate",
    ".env",
    ".key",
    ".pem",
    ".bak",
    ".swp",
)


def has_path_traversal(raw_path: str) -> bool:
    """Detect path traversal, backslashes, or null bytes in raw/encoded request paths."""
    lowered = raw_path.lower()
    if "\x00" in raw_path or "%00" in lowered or "%5c" in lowered or "\\" in raw_path:
        return True
    decoded = unquote(unquote(raw_path))
    if "\x00" in decoded or "\\" in decoded:
        return True
    segments = [seg for seg in decoded.split("/") if seg]
    return any(seg == ".." for seg in segments)


def resolve_path_within_roots(
    raw_path: str | Path,
    allowed_roots: tuple[Path, ...],
) -> Path:
    """Resolve a filesystem path and ensure it stays strictly inside allowed_roots."""
    candidate = Path(raw_path).resolve(strict=False)
    for root in allowed_roots:
        resolved_root = root.resolve(strict=False)
        if candidate.is_relative_to(resolved_root):
            return candidate
    raise PermissionError(f"path escapes allowed workspace roots: {candidate}")


def is_scanner_probe_path(path: str) -> bool:
    """Return True if the request path matches common automated exploit probes."""
    normalized = path.lower()
    if normalized.startswith("/api/"):
        return False
    if any(normalized.startswith(prefix) for prefix in BLOCKED_PREFIXES):
        return True
    if any(normalized.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        return True
    return False


def get_client_ip(request: Request) -> str:
    """Extract client IP, honoring the first entry in X-Forwarded-For behind proxies."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class SlidingWindowRateLimiter:
    """Thread-safe, memory-bounded per-key sliding-window rate limiter."""

    def __init__(self, *, max_keys: int = 2048) -> None:
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if limit <= 0 or window_seconds <= 0:
            return True, 0
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    self._prune_locked(cutoff)
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after

            bucket.append(now)
            return True, 0

    def _prune_locked(self, cutoff: float) -> None:
        stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]
        # If still full under heavy distributed probing, drop oldest inserted entries.
        if len(self._buckets) >= self._max_keys:
            drop_count = max(1, self._max_keys // 4)
            for k in list(self._buckets.keys())[:drop_count]:
                del self._buckets[k]


def _read_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        return default


def _apply_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=()",
    )
    return response


class SecurityHardeningMiddleware(BaseHTTPMiddleware):
    """Blocks obvious exploit probes, rate-limits auth endpoints, and adds security headers."""

    def __init__(
        self,
        app,
        *,
        login_limit: int | None = None,
        register_limit: int | None = None,
        window_seconds: int | None = None,
    ) -> None:
        super().__init__(app)
        self.login_limit = (
            login_limit if login_limit is not None else _read_int_env("AUTH_LOGIN_RATE_LIMIT", 10)
        )
        self.register_limit = (
            register_limit
            if register_limit is not None
            else _read_int_env("AUTH_REGISTER_RATE_LIMIT", 5)
        )
        self.window_seconds = (
            window_seconds
            if window_seconds is not None
            else _read_int_env("AUTH_RATE_LIMIT_WINDOW_SECONDS", 60)
        )
        self._limiter = SlidingWindowRateLimiter()

    async def dispatch(self, request: Request, call_next) -> Response:
        raw_path = request.scope.get("raw_path", b"").decode("latin-1", errors="ignore")
        path = request.url.path

        if has_path_traversal(raw_path or path) or has_path_traversal(path):
            return _apply_security_headers(PlainTextResponse("", status_code=400))

        if is_scanner_probe_path(path):
            return _apply_security_headers(PlainTextResponse("", status_code=404))

        if request.method == "POST":
            limit = 0
            scope = ""
            if path == "/api/v1/auth/login":
                limit = self.login_limit
                scope = "login"
            elif path == "/api/v1/auth/register":
                limit = self.register_limit
                scope = "register"

            if limit > 0:
                client_ip = get_client_ip(request)
                allowed, retry_after = self._limiter.allow(
                    f"{scope}:{client_ip}",
                    limit=limit,
                    window_seconds=self.window_seconds,
                )
                if not allowed:
                    resp = JSONResponse(
                        status_code=429,
                        content={"detail": "请求过于频繁，请稍后再试"},
                        headers={"Retry-After": str(retry_after)},
                    )
                    return _apply_security_headers(resp)

        response = await call_next(request)
        return _apply_security_headers(response)
