"""Phase C: phrase expression, guided melody, CC64 and playback segments."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models.arrangement_plan import ArrangementPlan, PhrasePlan
from backend.music.expression import build_expression_plan, dynamic_velocity
from backend.music.midi_generator import inspect_midi, write_midi
from backend.music.musicxml_parser import parse_musicxml
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.pipeline import build_score_from_musicxml
from backend.music.texture_arranger import _guide_bars
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"


def parsed_score():
    result = parse_musicxml(REFERENCE)
    assert result.song_score is not None
    return result.song_score


def _phrase(index: int, start: int, end: int, cadence: str) -> PhrasePlan:
    return PhrasePlan(
        index=index,
        section="body",
        start_bar=start,
        end_bar=end,
        start_beat=(start - 1) * 4.0,
        end_beat=end * 4.0,
        chords=(),
        cadence=cadence,
        cadence_bar=end if cadence != "none" else None,
        tension=0.35,
        melody_peak=67,
        melody_peak_name="G4",
        melody_final="C4",
        melody_density=1.0,
        suggested_hd=1.4,
        suggested_vd=2,
        suggested_texture="hymn",
    )


def test_expression_plan_is_deterministic_and_uses_phrase_shape() -> None:
    plan = build_arrangement_plan(parsed_score())
    expression = build_expression_plan(plan, bar_beats=4.0)

    assert len(expression.phrases) == len(plan.phrases)
    assert all(0.0 <= item.dynamic <= 1.0 for item in expression.phrases)
    assert expression.at_beat(0.0) is expression.phrases[0]
    assert expression.at_beat(999.0) is expression.phrases[-1]
    assert 1 <= dynamic_velocity(90, 0.5) <= 127


def test_texture_expression_writes_sustain_pedal_to_left_track(tmp_path: Path) -> None:
    score = build_score_from_musicxml(parsed_score(), pattern="texture")
    left = score.tracks[1]
    assert left.control_changes
    assert any(change.controller == 64 and change.value == 127 for change in left.control_changes)
    pedal_by_beat: dict[float, set[int]] = {}
    for change in left.control_changes:
        if change.controller == 64:
            pedal_by_beat.setdefault(change.beat, set()).add(change.value)
    assert all(len(values) == 1 for values in pedal_by_beat.values())
    assert score.metadata["texture"]["expression"]
    midi_path = write_midi(score, tmp_path / "texture.mid")
    report = inspect_midi(midi_path)
    assert report["control_changes"]
    assert any(item["controller"] == 64 for item in report["control_changes"])


def test_basic_pattern_expression_applies_phrase_dynamics() -> None:
    shaped = build_score_from_musicxml(parsed_score(), pattern="block")
    flat = build_score_from_musicxml(
        parsed_score(), pattern="block", expression=False
    )
    assert [note.velocity for note in shaped.notes] != [
        note.velocity for note in flat.notes
    ]
    assert all(1 <= note.velocity <= 127 for note in shaped.notes)


def test_basic_pattern_expression_writes_pedal_too() -> None:
    score = build_score_from_musicxml(parsed_score(), pattern="block")
    left = score.tracks[1]
    assert left.control_changes
    assert all(change.controller == 64 for change in left.control_changes)
    silent = build_score_from_musicxml(
        parsed_score(), pattern="block", expression=False
    )
    assert silent.tracks[1].control_changes == ()


def test_texture_without_expression_has_no_cc() -> None:
    score = build_score_from_musicxml(
        parsed_score(), pattern="texture", expression=False
    )
    assert score.tracks[1].control_changes == ()
    assert score.metadata["texture"]["expression"] == []


def test_guide_bars_include_phrase_cadence_and_segment_start() -> None:
    plan = ArrangementPlan(
        song_id="guide",
        title="guide",
        key="C",
        mode="major",
        tempo=80,
        time_signature="4/4",
        bar_beats=4.0,
        total_bars=8,
        phrase_bars=4,
        phrases=(
            _phrase(1, 1, 4, "none"),
            _phrase(2, 5, 8, "PAC"),
        ),
        warnings=(),
    )
    assert _guide_bars(plan, body_bars=8, segments=[{"start_bar": 7}]) == (1, 5, 7, 8)


def _api(tmp_path: Path):
    store = Store(connect(tmp_path / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    song = store.create_song("phase c")
    store.add_revision(song["id"], parsed_score(), source="omr")
    return client, song


def test_segments_round_trip_and_playback_lead_in(tmp_path: Path) -> None:
    client, song = _api(tmp_path)
    response = client.put(
        f"/api/v1/songs/{song['id']}/segments",
        json={
            "segments": [
                {
                    "name": "弱起副歌",
                    "start_bar": 1,
                    "end_bar": 2,
                    "start_offset_beats": 2,
                    "transition_bars": 1,
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    segment = body["segments"][0]
    assert segment["start_beat"] == 2.0
    assert segment["end_beat"] == 8.0
    assert segment["play_from_beat"] == 0.0
    assert body["revision"]["revision_no"] == 1
    revisions = client.get(f"/api/v1/songs/{song['id']}/revisions").json()
    assert len(revisions) == 1

    fetched = client.get(f"/api/v1/songs/{song['id']}/segments")
    assert fetched.status_code == 200
    assert fetched.json()["segments"][0]["name"] == "弱起副歌"

    bad = client.put(
        f"/api/v1/songs/{song['id']}/segments",
        json={"segments": [{"name": "x", "start_bar": 1, "end_bar": 1, "start_offset_beats": 4}]},
    )
    assert bad.status_code == 400


def test_arrangement_exposes_expression_guide_and_segments(tmp_path: Path) -> None:
    client, song = _api(tmp_path)
    client.put(
        f"/api/v1/songs/{song['id']}/segments",
        json={"segments": [{"name": "全曲", "start_bar": 1, "end_bar": 2, "transition_bars": 1}]},
    )
    response = client.post(
        f"/api/v1/songs/{song['id']}/arrangements",
        json={
            "pattern": "texture",
            "expression": True,
            "melody_mode": "guide",
            "interlude_bars": 1,
            "interlude_development": "sequence",
            "render_audio": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert body["config"]["expression"] is True
    assert body["config"]["melody_mode"] == "guide"
    assert body["config"]["interlude_development"] == "sequence"
    assert body["score"]["interlude_development"] == "sequence"
    assert body["score"]["melody_mode"] == "guide"
    segment = body["score"]["segments"][0]
    assert segment["name"] == "全曲"
    assert segment["start_beat"] == 0.0
    assert segment["play_from_beat"] == 0.0


def test_segments_survive_score_revision(tmp_path: Path) -> None:
    client, song = _api(tmp_path)
    client.put(
        f"/api/v1/songs/{song['id']}/segments",
        json={"segments": [{"name": "副歌", "start_bar": 1, "end_bar": 2}]},
    )

    document = client.get(f"/api/v1/songs/{song['id']}/score").json()
    score = document["score"]
    score["title"] = "edited title"
    patched = client.patch(
        f"/api/v1/songs/{song['id']}/score",
        json={"score": score, "message": "rename"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["revision"]["revision_no"] == 2

    fetched = client.get(f"/api/v1/songs/{song['id']}/segments")
    assert fetched.status_code == 200
    assert fetched.json()["segments"][0]["name"] == "副歌"
