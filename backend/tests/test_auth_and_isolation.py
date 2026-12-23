"""Tests for multi-user authentication, invite code, isolation, and daily quotas."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.config.auth_config import AuthConfig
from backend.storage.db import Store, connect


def _make_client(tmp_path: Path, **cfg_overrides) -> tuple[TestClient, Store]:
    store = Store(connect(tmp_path / "auth_test.sqlite3"))
    cfg = AuthConfig(
        auth_required=cfg_overrides.get("auth_required", True),
        allow_registration=cfg_overrides.get("allow_registration", True),
        invite_code=cfg_overrides.get("invite_code", ""),
        session_ttl_hours=24,
        cookie_name="ai_piano_session",
        cookie_secure=False,
        daily_recognition_quota=cfg_overrides.get("daily_recognition_quota", 2),
        daily_arrangement_quota=cfg_overrides.get("daily_arrangement_quota", 2),
        max_upload_mb=cfg_overrides.get("max_upload_mb", 1),
    )
    app = create_app(store=store, db_path=tmp_path / "auth_test.sqlite3", auth_config=cfg)
    return TestClient(app), store


def test_auth_required_blocks_unauthenticated_and_supports_invite_code(tmp_path: Path) -> None:
    client, store = _make_client(tmp_path, invite_code="BETA2026")
    try:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/v1/auth/config").json() == {
            "auth_required": True,
            "allow_registration": True,
            "invite_code_required": True,
        }
        assert client.get("/api/v1/songs").status_code == 401
        assert client.get("/api/v1/auth/me").status_code == 401

        bad = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "password123",
                "username": "Alice",
                "invite_code": "WRONG",
            },
        )
        assert bad.status_code == 403

        ok = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "password123",
                "username": "Alice",
                "invite_code": "BETA2026",
            },
        )
        assert ok.status_code == 201
        data = ok.json()
        assert data["user"]["email"] == "alice@example.com"
        assert data["user"]["username"] == "Alice"
        assert client.get("/api/v1/auth/me").json()["authenticated"] is True

        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "password123",
                "invite_code": "BETA2026",
            },
        )
        assert dup.status_code == 409

        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401

        bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.com", "password": "wrongpassword"},
        )
        assert bad_login.status_code == 401

        good_login = client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.com", "password": "password123"},
        )
        assert good_login.status_code == 200
    finally:
        store.close()


def test_multi_tenant_song_and_batch_isolation(tmp_path: Path) -> None:
    client, store = _make_client(tmp_path)
    try:
        alice_reg = client.post(
            "/api/v1/auth/register",
            json={"email": "alice@example.com", "password": "password123", "username": "Alice"},
        )
        alice_headers = {"Authorization": f"Bearer {alice_reg.json()['token']}"}

        bob_reg = client.post(
            "/api/v1/auth/register",
            json={"email": "bob@example.com", "password": "password123", "username": "Bob"},
        )
        bob_headers = {"Authorization": f"Bearer {bob_reg.json()['token']}"}

        alice_song = client.post(
            "/api/v1/songs",
            json={"title": "Alice Secret Song"},
            headers=alice_headers,
        ).json()
        bob_song = client.post(
            "/api/v1/songs",
            json={"title": "Bob Song"},
            headers=bob_headers,
        ).json()

        alice_list = client.get("/api/v1/songs", headers=alice_headers).json()
        bob_list = client.get("/api/v1/songs", headers=bob_headers).json()
        assert [s["id"] for s in alice_list] == [alice_song["id"]]
        assert [s["id"] for s in bob_list] == [bob_song["id"]]

        assert client.get(f"/api/v1/songs/{alice_song['id']}", headers=bob_headers).status_code == 404
        assert (
            client.patch(
                f"/api/v1/songs/{alice_song['id']}",
                json={"title": "Hacked"},
                headers=bob_headers,
            ).status_code
            == 404
        )
        assert (
            client.delete(f"/api/v1/songs/{alice_song['id']}", headers=bob_headers).status_code
            == 404
        )
        batch_res = client.post(
            "/api/v1/songs/batch",
            json={"action": "delete", "song_ids": [alice_song["id"], bob_song["id"]]},
            headers=bob_headers,
        ).json()
        assert batch_res["song_ids"] == [bob_song["id"]]
        assert batch_res["missing_ids"] == [alice_song["id"]]

        still_there = client.get(f"/api/v1/songs/{alice_song['id']}", headers=alice_headers)
        assert still_there.status_code == 200
        assert still_there.json()["title"] == "Alice Secret Song"

        oversized = client.post(
            f"/api/v1/songs/{alice_song['id']}/assets",
            files={"file": ("big.png", b"x" * (1024 * 1024 + 10), "image/png")},
            headers=alice_headers,
        )
        assert oversized.status_code == 413

        alice_uid = alice_reg.json()["user"]["id"]
        store.record_usage(alice_uid, "recognition")
        store.record_usage(alice_uid, "recognition")
        rec_res = client.post(
            f"/api/v1/songs/{alice_song['id']}/recognitions",
            json={"kind": "jianpu"},
            headers=alice_headers,
        )
        assert rec_res.status_code == 429
    finally:
        store.close()
