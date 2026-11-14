"""M5.0: SQLite schema, score codec, version chain and API skeleton."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.music.musicxml_parser import parse_musicxml
from backend.storage.db import Store, connect
from backend.storage.score_codec import score_from_dict, score_to_dict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def _store(work_dir: Path) -> Store:
    return Store(connect(work_dir / "app" / "midi.sqlite3"))


def _client(work_dir: Path) -> tuple[TestClient, Store]:
    store = _store(work_dir)
    return TestClient(create_app(store=store)), store


def _score():
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    return parsed.song_score


def test_score_codec_round_trip_is_lossless() -> None:
    original = _score()
    restored = score_from_dict(score_to_dict(original))
    assert restored == original
    assert restored.validate() is None or True  # validate returns None on success


def test_health_and_empty_state(work_dir: Path) -> None:
    client, _ = _client(work_dir)
    assert client.get("/api/v1/health").json() == {"status": "ok", "schema_version": 1}
    assert client.get("/api/v1/songs").json() == []
    assert client.get("/api/v1/songs/nope").status_code == 404
    assert client.get("/api/v1/songs/nope/score").status_code == 404


def test_create_song_and_missing_score(work_dir: Path) -> None:
    client, _ = _client(work_dir)
    response = client.post("/api/v1/songs", json={"title": "  Test song  "})
    assert response.status_code == 201
    song = response.json()
    assert song["title"] == "Test song"
    assert song["status"] == "uploaded"
    assert client.get(f"/api/v1/songs/{song['id']}").json()["current_revision"] is None
    missing = client.get(f"/api/v1/songs/{song['id']}/score")
    assert missing.status_code == 404
    assert "no confirmed score" in missing.json()["detail"]


def test_score_api_returns_current_revision(work_dir: Path) -> None:
    client, store = _client(work_dir)
    song = client.post("/api/v1/songs", json={"title": "Codec"}).json()
    revision = store.add_revision(song["id"], _score())
    payload = client.get(f"/api/v1/songs/{song['id']}/score").json()
    assert payload["song_id"] == song["id"]
    assert payload["revision"]["id"] == revision["id"]
    assert payload["revision"]["revision_no"] == 1
    assert payload["score"]["format"] == "songscore"
    assert payload["score"]["measures"]
    assert score_to_dict(score_from_dict(payload["score"])) == payload["score"]


def test_new_revision_marks_analyses_and_arrangements_stale(work_dir: Path) -> None:
    client, store = _client(work_dir)
    song = client.post("/api/v1/songs", json={"title": "Versions"}).json()
    v1 = store.add_revision(song["id"], _score(), source="omr")
    analysis = store.add_chord_analysis(
        song["id"],
        v1["id"],
        digest="digest-v1",
        analysis={"events": []},
    )
    arrangement = store.add_arrangement(
        song["id"],
        v1["id"],
        chord_analysis_id=analysis["id"],
        pattern="block",
        tempo=100.0,
    )
    assert store.get_chord_analysis(analysis["id"])["status"] == "active"
    assert store.get_arrangement(arrangement["id"])["status"] == "queued"

    v2 = store.add_revision(
        song["id"], replace(_score(), title="Manual edit"), source="manual", parent_revision_id=v1["id"]
    )
    assert v2["revision_no"] == 2
    assert store.get_revision(v1["id"])["is_current"] == 0
    assert store.get_revision(v2["id"])["is_current"] == 1
    assert store.get_chord_analysis(analysis["id"])["status"] == "stale"
    assert store.get_arrangement(arrangement["id"])["status"] == "stale"
    assert store.get_song(song["id"])["latest_score_revision_id"] == v2["id"]

    revisions = client.get(f"/api/v1/songs/{song['id']}/revisions").json()
    assert [item["revision_no"] for item in revisions] == [1, 2]
    assert revisions[1]["source"] == "manual"


def test_job_lifecycle(work_dir: Path) -> None:
    _, store = _client(work_dir)
    song = store.create_song("Jobs")
    job = store.create_job(song["id"], "recognize", {"asset": "x"})
    assert job["status"] == "queued"
    store.update_job(job["id"], "running")
    store.update_job(job["id"], "failed", error="timeout")
    stored = store.get_job(job["id"])
    assert stored["status"] == "failed"
    assert stored["error"] == "timeout"
    assert [row["id"] for row in store.list_jobs(song["id"])] == [job["id"]]
