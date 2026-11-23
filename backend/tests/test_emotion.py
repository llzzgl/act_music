"""Emotion presets: recommended tempo, density biases and expression."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.music.emotion import (
    EMOTIONS,
    apply_emotion,
    get_emotion,
    resolve_tempo,
    tempo_source,
)
from backend.music.expression import build_expression_plan
from backend.music.musicxml_parser import parse_musicxml
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.pipeline import build_score_from_musicxml
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def parsed_score():
    result = parse_musicxml(REFERENCE)
    assert result.song_score is not None
    return result.song_score


def test_emotion_catalog_has_labels_and_recommended_tempos() -> None:
    assert set(EMOTIONS) == {"neutral", "passionate", "solemn", "reverent", "joyful"}
    assert get_emotion("激情").key == "passionate"
    assert EMOTIONS["passionate"].recommended_tempo == 100
    assert EMOTIONS["solemn"].recommended_tempo == 72
    assert EMOTIONS["reverent"].recommended_tempo == 60
    assert EMOTIONS["joyful"].recommended_tempo == 112
    assert EMOTIONS["neutral"].recommended_tempo is None


def test_emotion_biases_density_and_texture() -> None:
    plan = build_arrangement_plan(parsed_score())
    passionate = apply_emotion(plan, "passionate")
    reverent = apply_emotion(plan, "reverent")

    assert passionate.phrases[0].suggested_hd > plan.phrases[0].suggested_hd
    assert reverent.phrases[0].suggested_hd < plan.phrases[0].suggested_hd
    assert reverent.phrases[0].suggested_texture == "hymn"
    assert all(item.suggested_texture == "hymn" for item in reverent.phrases)


def test_emotion_changes_expression_but_not_harmony() -> None:
    plan = build_arrangement_plan(parsed_score())
    neutral = build_expression_plan(plan, bar_beats=4.0)
    reverent = build_expression_plan(plan, bar_beats=4.0, emotion="reverent")
    joyful = build_expression_plan(plan, bar_beats=4.0, emotion="joyful")

    assert reverent.phrases[0].dynamic < neutral.phrases[0].dynamic
    assert all(item.articulation == "staccato" for item in joyful.phrases)
    assert all(not item.pedal for item in joyful.phrases)
    assert plan.phrases[0].chords == build_arrangement_plan(parsed_score()).phrases[0].chords


def test_tempo_resolution_keeps_explicit_override() -> None:
    assert resolve_tempo(80, "passionate", None) == 100.0
    assert resolve_tempo(80, "passionate", 63) == 63.0
    assert tempo_source("passionate", None) == "emotion"
    assert tempo_source("passionate", 63) == "explicit"

    score = build_score_from_musicxml(parsed_score(), pattern="texture", emotion="passionate")
    assert score.tempo == 100.0
    assert score.arrangement.emotion == "passionate"
    assert score.metadata["tempo_source"] == "emotion"

    overridden = build_score_from_musicxml(
        parsed_score(), pattern="texture", emotion="passionate", tempo=63
    )
    assert overridden.tempo == 63.0
    assert overridden.metadata["tempo_source"] == "explicit"


def _api(tmp_path: Path):
    store = Store(connect(tmp_path / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    song = store.create_song("emotion")
    store.add_revision(song["id"], parsed_score(), source="omr")
    return client, song


def test_api_uses_emotion_tempo_and_exposes_config(tmp_path: Path) -> None:
    client, song = _api(tmp_path)
    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={
            "pattern": "texture",
            "emotion": "reverent",
            "tempo": None,
            "render_audio": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tempo"] == 60.0
    assert body["config"]["emotion"] == "reverent"
    assert body["config"]["recommended_tempo"] == 60
    assert body["config"]["tempo_source"] == "emotion"
    assert body["score"]["note_count"] > 0
