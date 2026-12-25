"""Tests for HTTP security hardening middleware."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.config.auth_config import AuthConfig
from backend.storage.db import Store, connect


def _make_client(tmp_path: Path, monkeypatch) -> TestClient:
    monkeypatch.setenv("AUTH_LOGIN_RATE_LIMIT", "3")
    monkeypatch.setenv("AUTH_REGISTER_RATE_LIMIT", "2")
    monkeypatch.setenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "60")
    db_path = tmp_path / "sec.sqlite3"
    store = Store(connect(db_path))
    auth_cfg = AuthConfig(
        auth_required=True,
        allow_registration=True,
        invite_code="SECRET_LONG_CODE",
        session_ttl_hours=24,
        cookie_name="ai_piano_session",
        cookie_secure=False,
        daily_recognition_quota=20,
        daily_arrangement_quota=30,
        max_upload_mb=20,
    )
    app = create_app(store=store, auth_config=auth_cfg)
    return TestClient(app)


def test_scanner_paths_return_empty_404_with_security_headers(tmp_path: Path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    for probe in [
        "/.env",
        "/.env.production",
        "/.git/HEAD",
        "/.ssh/id_rsa",
        "/wp-admin/setup-config.php",
        "/phpinfo.php",
        "/backup.sql",
        "/terraform.tfstate",
        "/docker-compose.yml",
        "/actuator/heapdump",
    ]:
        res = client.get(probe)
        assert res.status_code == 404, f"expected 404 for {probe}, got {res.status_code}"
        assert res.text == ""
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert res.headers.get("referrer-policy") == "no-referrer"
        assert "camera=()" in res.headers.get("permissions-policy", "")


def test_normal_endpoints_include_security_headers(tmp_path: Path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert res.headers.get("referrer-policy") == "no-referrer"


def test_auth_endpoints_rate_limited_per_forwarded_ip(tmp_path: Path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)
    ip_a = {"X-Forwarded-For": "203.0.113.10, 127.0.0.1"}
    ip_b = {"X-Forwarded-For": "203.0.113.20"}

    # Login limit is 3 per 60s
    for _ in range(3):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
            headers=ip_a,
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong"},
        headers=ip_a,
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1

    # Different IP is still allowed
    other = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong"},
        headers=ip_b,
    )
    assert other.status_code == 401

    # Register limit is 2 per 60s
    for _ in range(2):
        res = client.post(
            "/api/v1/auth/register",
            json={
                "email": "bot@example.com",
                "password": "password123",
                "username": "bot",
                "invite_code": "WRONG",
            },
            headers=ip_a,
        )
        assert res.status_code == 403

    reg_blocked = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bot@example.com",
            "password": "password123",
            "username": "bot",
            "invite_code": "WRONG",
        },
        headers=ip_a,
    )
    assert reg_blocked.status_code == 429


def test_path_traversal_and_workspace_escape_blocked(tmp_path: Path, monkeypatch):
    client = _make_client(tmp_path, monkeypatch)

    # Raw/encoded traversal attempts rejected before routing
    for bad_path in [
        "/app/../../etc/passwd",
        "/app/%2e%2e/%2e%2e/etc/passwd",
        "/api/v1/assets/..%2f..%2fetc%2fpasswd/file",
        "/app/assets/foo\\bar",
    ]:
        res = client.get(bad_path)
        assert res.status_code in (400, 404), f"expected 400/404 for {bad_path}, got {res.status_code}"

    # Register user and verify DB asset pointing outside workspace returns 403
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@example.com",
            "password": "password123",
            "username": "Owner",
            "invite_code": "SECRET_LONG_CODE",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    song = client.post("/api/v1/songs", json={"title": "Test"}, headers=headers)
    assert song.status_code == 201
    song_id = song.json()["id"]

    outside_file = Path("/etc/hosts")
    store = client.app.state.store
    asset = store.add_asset(song_id, "original", str(outside_file), content_type="text/plain")
    escape_res = client.get(f"/api/v1/assets/{asset['id']}/file", headers=headers)
    assert escape_res.status_code == 403
