"""M5.1: upload an image, run recognition in the background, read the result."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.omr.audiveris_engine import AudiverisError, find_audiveris_root
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IMAGE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "score_images" / "c_major_basic-p1.png"


def _client(work_dir: Path) -> tuple[TestClient, Store, Path]:
    db_path = work_dir / "app" / "midi.sqlite3"
    store = Store(connect(db_path))
    return TestClient(create_app(store=store, db_path=db_path)), store, db_path


def _require_audiveris() -> None:
    """Skip instead of failing when the optional OMR engine is not installed."""
    try:
        find_audiveris_root()
    except AudiverisError as exc:
        pytest.skip(str(exc))


def _wait(client: TestClient, run_id: str, timeout: float = 240.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/v1/recognitions/{run_id}").json()
        if run["status"] in {"completed", "needs_review", "failed"}:
            return run
        time.sleep(0.5)
    raise AssertionError(f"recognition did not finish within {timeout}s")


def test_upload_then_recognition_needs_review(work_dir: Path) -> None:
    _require_audiveris()
    client, _store, _db = _client(work_dir)
    with client:
        song = client.post("/api/v1/songs", json={"title": "OMR upload"}).json()
        uploaded = client.post(
            f"/api/v1/songs/{song['id']}/assets",
            files={"file": ("c_major_basic.png", IMAGE.read_bytes(), "image/png")},
        )
        assert uploaded.status_code == 201, uploaded.text
        asset = uploaded.json()
        assert asset["kind"] == "original"

        started = client.post(
            f"/api/v1/songs/{song['id']}/recognitions",
            json={"asset_id": asset["id"]},
        )
        assert started.status_code == 202, started.text
        run = started.json()
        assert run["status"] == "queued"

        finished = _wait(client, run["id"])
        assert finished["status"] == "needs_review", finished
        assert finished["grade"] == "B"
        assert finished["manual_review_required"] is True
        assert finished["mxl_asset_id"]
        assert any("key signature" in warning for warning in finished["warnings"])
        assert finished["statistics"]["notes"] == 8

        detail = client.get(f"/api/v1/songs/{song['id']}").json()
        assert detail["status"] == "needs_review"
        assert detail["current_revision"]["source"] == "omr"
        assert detail["latest_recognition"]["grade"] == "B"
        assert detail["latest_recognition"]["manual_review_required"] is True
        assert any(issue["kind"] == "measure_duration" for issue in detail["latest_recognition"]["issues"])

        original = client.get(f"/api/v1/assets/{asset['id']}/file")
        assert original.status_code == 200
        assert original.headers["content-type"].startswith("image/")

        musicxml = client.get(f"/api/v1/songs/{song['id']}/score/musicxml")
        assert musicxml.status_code == 200
        assert "<score-partwise" in musicxml.text

        score = client.get(f"/api/v1/songs/{song['id']}/score")
        assert score.status_code == 200
        payload = score.json()
        assert payload["revision"]["note_count"] == 8
        assert payload["score"]["format"] == "songscore"


def test_short_final_bar_is_repaired_before_arrangement(work_dir: Path) -> None:
    _require_audiveris()
    client, _store, _db = _client(work_dir)
    with client:
        song = client.post("/api/v1/songs", json={"title": "short tail"}).json()
        asset = client.post(
            f"/api/v1/songs/{song['id']}/assets",
            files={"file": ("c_major_basic.png", IMAGE.read_bytes(), "image/png")},
        ).json()
        run = client.post(
            f"/api/v1/songs/{song['id']}/recognitions", json={"asset_id": asset["id"]}
        ).json()
        finished = _wait(client, run["id"])
        assert finished["status"] == "needs_review"
        assert any(issue["kind"] == "final_bar_repaired" for issue in finished["issues"])

        score = client.get(f"/api/v1/songs/{song['id']}/score").json()["score"]
        assert score["measures"][-1]["duration"] == 4.0

        chords = client.get(f"/api/v1/songs/{song['id']}/chords").json()
        assert chords["windows"][-1]["start_beat"] + chords["windows"][-1]["duration"] == 8.0

        arrangement = client.post(
            f"/api/v1/songs/{song['id']}/arrangements",
            json={"pattern": "block", "intro_bars": 0, "outro_bars": 0, "render_audio": False},
        )
        assert arrangement.status_code == 200, arrangement.text
        assert arrangement.json()["score"]["total_beats"] == 8.0


def test_unreadable_upload_fails_without_revision(work_dir: Path) -> None:
    client, _store, _db = _client(work_dir)
    with client:
        song = client.post("/api/v1/songs", json={"title": "broken"}).json()
        uploaded = client.post(
            f"/api/v1/songs/{song['id']}/assets",
            files={"file": ("broken.png", b"not an image", "image/png")},
        )
        assert uploaded.status_code == 201
        run = client.post(
            f"/api/v1/songs/{song['id']}/recognitions",
            json={"asset_id": uploaded.json()["id"]},
        ).json()
        finished = _wait(client, run["id"])
        assert finished["status"] == "failed"
        assert finished["errors"]
        assert client.get(f"/api/v1/songs/{song['id']}/score").status_code == 404


def test_upload_rejects_unsupported_type(work_dir: Path) -> None:
    client, _store, _db = _client(work_dir)
    with client:
        song = client.post("/api/v1/songs", json={"title": "txt"}).json()
        response = client.post(
            f"/api/v1/songs/{song['id']}/assets",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 400
        assert "unsupported file type" in response.json()["detail"]
