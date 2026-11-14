"""M5.3: manual note corrections append auditable revisions."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.music.musicxml_parser import parse_musicxml
from backend.storage.db import Store, connect
from backend.storage.score_codec import score_from_dict, score_to_dict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def _setup(work_dir: Path):
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    score = parsed.song_score
    song = store.create_song("manual edit")
    revision = store.add_revision(song["id"], score, source="omr")
    store.add_chord_analysis(
        song["id"], revision["id"], digest="digest-before", analysis={"events": []}
    )
    return client, store, song, revision, score


def test_edit_appends_manual_revision_and_keeps_omr(work_dir: Path) -> None:
    client, store, song, revision, score = _setup(work_dir)
    payload = score_to_dict(score)
    payload["notes"][0]["pitch"] = 62
    payload["notes"][0]["velocity"] = 90

    response = client.patch(
        f"/api/v1/songs/{song['id']}/score",
        json={"score": payload, "message": "D4 instead of C4"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"]["revision_no"] == 2
    assert body["revision"]["source"] == "manual"
    assert body["revision"]["parent_revision_id"] == revision["id"]
    assert body["validation"]["note_count_before"] == body["validation"]["note_count_after"]

    current = client.get(f"/api/v1/songs/{song['id']}/score").json()
    pitches = [note["pitch"] for note in current["score"]["notes"]]
    assert pitches[0] == 62
    assert score_from_dict(current["score"]).validate() is None

    # The OMR revision is immutable.
    import json

    omr = store.get_revision(revision["id"])
    assert score_from_dict(json.loads(omr["score_json"])).all_notes[0].pitch == 60

    # Chord analyses computed on the old revision are marked stale.
    analyses = store.conn.execute(
        "SELECT status FROM chord_analyses WHERE song_id = ?", (song["id"],)
    ).fetchall()
    assert [row["status"] for row in analyses] == ["stale"]


def test_note_moved_outside_the_song_is_rejected(work_dir: Path) -> None:
    client, _store, song, _revision, score = _setup(work_dir)
    payload = score_to_dict(score)
    payload["notes"][0]["start_beat"] = 999.0

    response = client.patch(f"/api/v1/songs/{song['id']}/score", json={"score": payload})
    assert response.status_code == 400
    assert "does not start inside any measure" in response.json()["detail"]


def test_time_signature_that_breaks_bar_length_is_rejected(work_dir: Path) -> None:
    client, _store, song, _revision, score = _setup(work_dir)
    payload = score_to_dict(score)
    payload["time_signature_events"][0]["time_signature"] = {
        "numerator": 3,
        "denominator": 4,
    }

    response = client.patch(f"/api/v1/songs/{song['id']}/score", json={"score": payload})
    assert response.status_code == 400
    assert "time signature" in response.json()["detail"]


def test_measure_grid_cannot_change(work_dir: Path) -> None:
    client, _store, song, _revision, score = _setup(work_dir)
    payload = score_to_dict(score)
    payload["measures"] = payload["measures"][:1]

    response = client.patch(f"/api/v1/songs/{song['id']}/score", json={"score": payload})
    assert response.status_code == 400
    assert "measure grid" in response.json()["detail"]
