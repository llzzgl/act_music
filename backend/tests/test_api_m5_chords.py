"""M5.4: chord analysis, manual correction, split windows and re-arrangement."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.audio.audio_renderer import inspect_wav
from backend.music.musicxml_parser import parse_musicxml
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def _setup(work_dir: Path):
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    song = store.create_song("chord edit")
    store.add_revision(song["id"], parsed.song_score, source="omr")
    return client, store, song


def _setup_with_printed_grid(work_dir: Path):
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    parsed = parse_musicxml(REFERENCE)
    assert parsed.song_score is not None
    grid = [
        {
            "bar": 1,
            "start_beat": 0.0,
            "duration": 4.0,
            "symbol": "A",
            "root_pc": 9,
            "quality": "maj",
            "bass_pc": None,
            "inversion": 0,
            "source": "printed",
            "confidence": 0.98,
        },
        {
            "bar": 2,
            "start_beat": 4.0,
            "duration": 4.0,
            "symbol": "D/A",
            "root_pc": 2,
            "quality": "maj",
            "bass_pc": 9,
            "inversion": 2,
            "source": "printed",
            "confidence": 0.97,
        },
    ]
    score = replace(
        parsed.song_score,
        metadata={
            **parsed.song_score.metadata,
            "chord_grid": grid,
            "chord_warnings": ["bar 2: low-confidence printed chord D/A (0.55)"],
        },
    )
    song = store.create_song("printed chords")
    store.add_revision(song["id"], score, source="omr")
    return client, store, song


def test_auto_analysis_windows(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    body = client.get(f"/api/v1/songs/{song['id']}/chords").json()
    assert body["key_signature"] == "C major"
    assert [window["symbol"] for window in body["windows"]] == ["C", "G"]
    assert body["windows"][0]["candidates"]
    assert body["windows"][0]["candidates"][0]["score"] >= body["windows"][0]["candidates"][-1]["score"]
    assert body["windows"][0]["start_beat"] == 0.0
    assert body["windows"][1]["start_beat"] == 4.0


def test_edit_and_restore(work_dir: Path) -> None:
    client, _store, song = _setup(work_dir)
    response = client.patch(
        f"/api/v1/songs/{song['id']}/chords/0",
        json={"root_pc": 9, "quality": "min", "inversion": 0},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    first = body["windows"][0]
    assert first["symbol"] == "Am"
    assert first["source"] == "manual"
    assert first["is_locked"] is True
    assert body["source"] == "manual"

    restored = client.post(f"/api/v1/songs/{song['id']}/chords/restore-all").json()
    assert restored["windows"][0]["symbol"] == "C"
    assert restored["windows"][0]["source"] == "inferred"
    assert len(restored["windows"]) == 2


def test_split_window(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    response = client.post(
        f"/api/v1/songs/{song['id']}/chords/0/split", json={"index": 0, "at_beat": 2.0}
    )
    assert response.status_code == 200, response.text
    windows = response.json()["windows"]
    assert len(windows) == 3
    assert windows[0]["start_beat"] == 0.0 and windows[0]["duration"] == 2.0
    assert windows[1]["start_beat"] == 2.0 and windows[1]["duration"] == 2.0
    assert windows[2]["start_beat"] == 4.0

    # A split point too close to an edge is rejected.
    bad = client.post(
        f"/api/v1/songs/{song['id']}/chords/0/split", json={"index": 0, "at_beat": 0.1}
    )
    assert bad.status_code == 400
    assert "at least" in bad.json()["detail"]


def test_restore_single_after_edit(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    client.patch(f"/api/v1/songs/{song['id']}/chords/1", json={"root_pc": 0, "quality": "maj"})
    body = client.post(f"/api/v1/songs/{song['id']}/chords/1/restore").json()
    assert body["windows"][1]["symbol"] == "G"
    assert body["windows"][1]["is_locked"] is False


def test_invalid_quality_and_inversion(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    bad_quality = client.patch(
        f"/api/v1/songs/{song['id']}/chords/0", json={"quality": "quartal"}
    )
    assert bad_quality.status_code == 400
    bad_inversion = client.patch(
        f"/api/v1/songs/{song['id']}/chords/0", json={"quality": "maj", "inversion": 3}
    )
    assert bad_inversion.status_code == 400
    assert "inversion" in bad_inversion.json()["detail"]


def test_render_arrangement_and_staleness(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={"pattern": "block", "tempo": 100, "intro_bars": 0, "outro_bars": 0, "render_audio": False},
    )
    assert response.status_code == 200, response.text
    arrangement = response.json()
    assert arrangement["status"] == "ready"
    assert arrangement["tempo"] == 100.0
    assert arrangement["score"]["total_bars"] == 2
    assert arrangement["score"]["bar_beats"] == 4.0
    assert [section["name"] for section in arrangement["score"]["sections"]] == ["body"]
    timeline = arrangement["score"]["timeline"]
    assert [bar["bar"] for bar in timeline["bars"]] == [1, 2]
    assert timeline["bars"][0]["start_beat"] == 0.0
    assert timeline["bars"][1]["start_beat"] == 4.0
    assert timeline["total_beats"] == 8.0
    assert arrangement["midi_asset_id"]

    midi = client.get(f"/api/v1/arrangements/{arrangement['id']}/midi")
    assert midi.status_code == 200
    assert midi.headers["content-type"] == "audio/midi"

    # Any chord edit invalidates the rendered arrangement.
    client.patch(f"/api/v1/songs/{song['id']}/chords/0", json={"root_pc": 5, "quality": "maj"})
    after = client.get(f"/api/v1/arrangements/{arrangement['id']}").json()
    assert after["status"] == "stale"


def test_texture_pattern_via_api(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={
            "pattern": "texture",
            "intro_bars": 0,
            "outro_bars": 0,
            "render_audio": False,
        },
    )
    assert response.status_code == 200, response.text
    arrangement = response.json()
    assert arrangement["pattern"] == "texture"
    assert arrangement["score"]["total_bars"] == 2
    assert arrangement["midi_asset_id"]


def test_render_audio(work_dir: Path) -> None:
    client, _, song = _setup(work_dir)
    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={"pattern": "arpeggio", "intro_bars": 0, "outro_bars": 0, "render_audio": True},
    )
    assert response.status_code == 200, response.text
    arrangement = response.json()
    assert arrangement["wav_asset_id"]
    audio = client.get(f"/api/v1/arrangements/{arrangement['id']}/audio")
    assert audio.status_code == 200
    assert audio.headers["content-type"] == "audio/wav"
    assert len(audio.content) > 44


def test_printed_chord_grid_prefills_and_symbol_edit(work_dir: Path) -> None:
    client, _, song = _setup_with_printed_grid(work_dir)

    body = client.get(f"/api/v1/songs/{song['id']}/chords").json()
    assert body["source"] == "printed"
    assert [window["symbol"] for window in body["windows"]] == ["A", "D/A"]
    assert body["windows"][0]["source"] == "printed"
    assert body["windows"][0]["candidates"] == []
    assert body["warnings"] == ["bar 2: low-confidence printed chord D/A (0.55)"]

    edited = client.patch(
        f"/api/v1/songs/{song['id']}/chords/1",
        json={"symbol": "E/G#"},
    ).json()
    window = edited["windows"][1]
    assert window["symbol"] == "E/G#"
    assert window["root_pc"] == 4
    assert window["bass_pc"] == 8
    assert window["inversion"] == 1
    assert window["source"] == "manual"
    assert edited["source"] == "manual"

    restored = client.post(f"/api/v1/songs/{song['id']}/chords/restore-all").json()
    assert [window["symbol"] for window in restored["windows"]] == ["A", "D/A"]
    assert restored["source"] == "printed"


def test_arrangement_repeats_and_song_sections(work_dir: Path) -> None:
    client, _, song = _setup_with_printed_grid(work_dir)

    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={
            "pattern": "block",
            "intro_bars": 4,
            "outro_bars": 4,
            "body_repeats": 2,
            "song_sections": True,
            "render_audio": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["score"]["total_bars"] == 12
    assert [section["name"] for section in body["score"]["sections"]] == [
        "intro",
        "body",
        "body_2",
        "outro",
    ]
    assert body["config"]["body_repeats"] == 2
    assert body["config"]["song_sections"] is True


def test_arrangement_history_and_tail_trim(work_dir: Path) -> None:
    client, _store, song = _setup(work_dir)
    first = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={"pattern": "block", "intro_bars": 0, "outro_bars": 0, "render_audio": False},
    ).json()
    second = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={
            "pattern": "arpeggio",
            "intro_bars": 0,
            "outro_bars": 0,
            "trim_tail": True,
            "render_audio": True,
        },
    ).json()

    assert second["wav_asset_id"]
    info = inspect_wav(second["wav_path"])
    assert info.duration_seconds == pytest.approx(second["score"]["duration_seconds"], abs=0.1)
    assert second["config"]["trim_tail"] is True
    assert second["config"]["score_summary"]["total_bars"] == 2

    history = client.get(f"/api/v1/songs/{song['id']}/arrangements")
    assert history.status_code == 200
    items = history.json()
    assert [item["id"] for item in items] == [second["id"], first["id"]]
    assert items[0]["score"]["total_bars"] == 2
