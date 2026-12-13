"""Tests for the saved songs library endpoints and title lookup."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.music.musicxml_parser import parse_musicxml
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def _client(work_dir: Path) -> tuple[TestClient, Store]:
    db_path = work_dir / "app" / "midi.sqlite3"
    store = Store(connect(db_path))
    return TestClient(create_app(store=store, db_path=db_path)), store


def test_list_songs_and_find_by_title(work_dir: Path) -> None:
    client, store = _client(work_dir)
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    score = parsed.song_score

    with client:
        s1 = client.post("/api/v1/songs", json={"title": "世上之光"}).json()
        s2 = client.post("/api/v1/songs", json={"title": "世上之光"}).json()
        s3 = client.post("/api/v1/songs", json={"title": "奇异恩典"}).json()

        store.add_revision(s1["id"], score, source="omr")

        all_songs = client.get("/api/v1/songs").json()
        assert len(all_songs) == 3
        by_id = {item["id"]: item for item in all_songs}
        assert by_id[s1["id"]]["note_count"] == len(score.all_notes)
        assert by_id[s1["id"]]["measure_count"] == len(score.measures)
        assert by_id[s1["id"]]["key_label"] == score.key_signature
        assert by_id[s1["id"]]["arrangement_count"] == 0
        assert by_id[s1["id"]]["has_ready_arrangement"] is False

        filtered = client.get("/api/v1/songs", params={"q": "奇异"}).json()
        assert [item["id"] for item in filtered] == [s3["id"]]

        same_title = client.get("/api/v1/songs/by-title", params={"title": "  世上之光 "}).json()
        assert {item["id"] for item in same_title} == {s1["id"], s2["id"]}


def test_rename_delete_and_batch_songs(work_dir: Path) -> None:
    client, store = _client(work_dir)
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    score = parsed.song_score

    with client:
        s1 = client.post("/api/v1/songs", json={"title": "旧歌名 A"}).json()
        s2 = client.post("/api/v1/songs", json={"title": "旧歌名 B"}).json()
        s3 = client.post("/api/v1/songs", json={"title": "保留曲目"}).json()

        store.add_revision(s1["id"], score, source="omr")

        # Create a real file asset on disk to verify cleanup on delete
        asset_file = work_dir / "test_score.png"
        asset_file.write_bytes(b"fake-png-data")
        store.add_asset(s1["id"], "image", asset_file, content_type="image/png")

        # Single rename
        renamed = client.patch(f"/api/v1/songs/{s1['id']}", json={"title": "  新歌名 A  "})
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "新歌名 A"

        # Blank rename rejected
        blank = client.patch(f"/api/v1/songs/{s1['id']}", json={"title": "   "})
        assert blank.status_code == 400

        # Missing song 404
        assert client.patch("/api/v1/songs/nonexistent", json={"title": "x"}).status_code == 404

        # Batch rename
        batch_ren = client.post(
            "/api/v1/songs/batch",
            json={"action": "rename", "song_ids": [s1["id"], s2["id"]], "title": "统一组名"},
        )
        assert batch_ren.status_code == 200
        assert batch_ren.json()["affected_count"] == 2
        assert batch_ren.json()["missing_ids"] == []
        assert client.get(f"/api/v1/songs/{s1['id']}").json()["title"] == "统一组名"
        assert client.get(f"/api/v1/songs/{s2['id']}").json()["title"] == "统一组名"

        # Batch rename without title rejected
        bad_batch = client.post(
            "/api/v1/songs/batch",
            json={"action": "rename", "song_ids": [s1["id"]], "title": "  "},
        )
        assert bad_batch.status_code == 400

        # Single delete removes DB row + disk asset
        deleted = client.delete(f"/api/v1/songs/{s1['id']}")
        assert deleted.status_code == 200
        assert not asset_file.exists()
        assert client.get(f"/api/v1/songs/{s1['id']}").status_code == 404
        assert client.delete(f"/api/v1/songs/{s1['id']}").status_code == 404

        # Batch delete with one existing and one missing id
        batch_del = client.post(
            "/api/v1/songs/batch",
            json={"action": "delete", "song_ids": [s2["id"], "missing_id"]},
        )
        assert batch_del.status_code == 200
        assert batch_del.json()["affected_count"] == 1
        assert batch_del.json()["missing_ids"] == ["missing_id"]

        remaining = client.get("/api/v1/songs").json()
        assert [item["id"] for item in remaining] == [s3["id"]]

