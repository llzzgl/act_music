"""Tests for the arrangement-coordinate global plan."""

from __future__ import annotations

from pathlib import Path

from backend.models.song_score import MusicNote
from backend.music.chord_analysis import analyze_chords
from backend.music.global_plan import apply_global_dynamics, build_global_plan
from backend.music.musicxml_parser import parse_musicxml
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.pipeline import build_score_from_analysis

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def _global_plan():
    parsed = parse_musicxml(FIXTURES / "c_major_basic.musicxml").song_score
    assert parsed is not None
    analysis = analyze_chords(parsed)
    phrase_plan = build_arrangement_plan(parsed, analysis=analysis)
    plan = build_global_plan(
        parsed,
        phrase_plan,
        intro_bars=2,
        body_repeats=2,
        outro_bars=2,
        pattern="arpeggio",
        emotion="neutral",
        melody_mode="throughout",
    )
    return parsed, analysis, plan


def test_global_plan_sections_and_phrases_cover_the_arrangement() -> None:
    _, _, plan = _global_plan()
    assert plan.total_bars == 8
    assert plan.total_beats == 32.0
    assert [section.name for section in plan.sections] == [
        "intro",
        "body",
        "body_2",
        "outro",
    ]
    assert [(s.start_bar, s.end_bar) for s in plan.sections] == [
        (1, 2),
        (3, 4),
        (5, 6),
        (7, 8),
    ]
    assert all(section.phrase_indices for section in plan.sections)
    assert plan.phrases[0].start_bar == 1
    assert plan.phrases[-1].end_bar == 8


def test_global_dynamics_stay_in_range_and_phrase_density_is_used() -> None:
    _, _, plan = _global_plan()
    notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=4.0, velocity=100),
        MusicNote(pitch=64, start_beat=8.0, duration=4.0, velocity=100),
    ]
    shaped = apply_global_dynamics(notes, plan)
    assert len(shaped) == 2
    assert all(1 <= note.velocity <= 127 for note in shaped)
    assert shaped[0].velocity < shaped[1].velocity


def test_arrangement_metadata_contains_the_global_plan() -> None:
    parsed, analysis, _ = _global_plan()
    score = build_score_from_analysis(
        parsed,
        analysis,
        pattern="arpeggio",
        intro_bars=2,
        outro_bars=2,
        body_repeats=2,
    )
    plan = score.metadata["global_plan"]
    assert plan["total_bars"] == 8
    assert [section["name"] for section in plan["sections"]] == [
        "intro",
        "body",
        "body_2",
        "outro",
    ]
    assert score.validate() is None


def test_global_plan_includes_the_instrumental_interlude() -> None:
    parsed = parse_musicxml(FIXTURES / "c_major_basic.musicxml").song_score
    assert parsed is not None
    analysis = analyze_chords(parsed)
    phrase_plan = build_arrangement_plan(parsed, analysis=analysis)
    plan = build_global_plan(
        parsed,
        phrase_plan,
        intro_bars=2,
        body_repeats=1,
        interlude_bars=2,
        outro_bars=2,
        pattern="arpeggio",
        emotion="neutral",
        melody_mode="throughout",
    )

    assert [section.name for section in plan.sections] == [
        "intro",
        "body",
        "interlude",
        "outro",
    ]
    assert plan.total_bars == 8
    assert plan.total_beats == 32.0
    assert [s.start_bar for s in plan.sections] == [1, 3, 5, 7]
    interlude = plan.section_at_bar(5)
    assert interlude is not None and interlude.kind == "interlude"
    assert interlude.density == 1.2
    assert plan.section_at_beat(16.0).name == "interlude"
    assert plan.sections[2].phrase_indices == ()
    assert all(phrase.section != "interlude" for phrase in plan.phrases)
