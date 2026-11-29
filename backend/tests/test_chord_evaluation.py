"""Chord-inference accuracy on the hand-annotated evaluation dataset."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.chord_event import ChordAnalysis, ChordEvent
from backend.music.chord_analysis import analyze_chords
from backend.music.chord_evaluation import (
    Annotation,
    WindowLabel,
    evaluate,
    evaluate_dataset,
    format_evaluations,
    load_dataset,
)
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).parent / "fixtures" / "chords"
EXPECTED = FIXTURES / "expected"


def test_dataset_covers_major_and_minor_keys() -> None:
    annotations = load_dataset(EXPECTED)
    assert [annotation.name for annotation in annotations] == [
        "a_minor_progression",
        "c_major7_progression",
        "c_major_borrowed",
        "c_major_progression",
        "c_sus",
        "f_major_progression",
        "g7_first_inversion",
        "g_major_cadence",
    ]
    expected_windows = {
        "a_minor_progression": 4,
        "c_major7_progression": 4,
        "c_major_borrowed": 4,
        "c_major_progression": 4,
        "c_sus": 4,
        "f_major_progression": 4,
        "g7_first_inversion": 2,
        "g_major_cadence": 4,
    }
    assert sum(expected_windows.values()) == 30
    for annotation in annotations:
        assert len(annotation.windows) == expected_windows[annotation.name]
        assert annotation.musicxml_path.exists()


def test_hand_checked_labels_are_met() -> None:
    """The labelled set is intentionally simple; any regression must fail here."""
    evaluations = evaluate_dataset(EXPECTED)
    expected_windows = {
        "a_minor_progression": 4,
        "c_major7_progression": 4,
        "c_major_borrowed": 4,
        "c_major_progression": 4,
        "c_sus": 4,
        "f_major_progression": 4,
        "g7_first_inversion": 2,
        "g_major_cadence": 4,
    }
    assert len(evaluations) == 8
    for evaluation in evaluations:
        assert evaluation.windows == expected_windows[evaluation.name]
        assert evaluation.top1_accuracy == 1.0, format_evaluations((evaluation,))
        assert evaluation.top3_recall == 1.0
        assert evaluation.root_accuracy == 1.0
        assert evaluation.quality_accuracy == 1.0
        assert evaluation.inversion_accuracy == 1.0
        assert evaluation.misses == ()


def test_candidates_are_ranked_and_limited_by_top_k() -> None:
    parsed = parse_musicxml(FIXTURES / "major" / "c_major_progression.musicxml")
    assert parsed.song_score is not None
    analysis = analyze_chords(parsed.song_score, top_k=2)
    first = analysis.events[0]
    assert len(first.candidates) == 2
    assert first.candidates[0].root_pc == first.root_pc
    assert first.candidates[0].quality == first.quality
    assert first.candidates[0].score >= first.candidates[1].score
    # The margin heuristic is deliberately conservative, never a probability of 1.
    assert first.confidence is not None
    assert 0.01 <= first.confidence <= 0.99
    assert all(event.confidence is not None for event in analysis.events)
    evaluation = evaluate_dataset(EXPECTED)[0]
    assert 0.0 <= evaluation.mean_confidence <= 1.0
    assert 0.0 <= evaluation.brier <= 1.0
    assert 0.0 <= evaluation.ece <= 1.0


def test_an_acceptable_alternative_counts_as_a_hit() -> None:
    label = WindowLabel(
        start_beat=0.0,
        duration=4.0,
        root_pc=9,
        quality="min",
        acceptable=((0, "maj"),),
    )
    annotation = Annotation("synthetic", Path("synthetic.musicxml"), "C major", (label,))
    event = ChordEvent(
        root_pc=0,
        quality="maj",
        start_beat=0.0,
        duration=4.0,
        candidates=(),
    )
    evaluation = evaluate(ChordAnalysis("C major", "C major", (event,)), annotation)
    assert evaluation.top1_accuracy == 1.0
    assert evaluation.root_accuracy == 0.0
    assert evaluation.quality_accuracy == 0.0


def test_window_count_mismatch_is_reported() -> None:
    label = WindowLabel(start_beat=0.0, duration=4.0, root_pc=0, quality="maj")
    annotation = Annotation("short", Path("x.musicxml"), "C major", (label, label))
    event = ChordEvent(root_pc=0, quality="maj", start_beat=0.0, duration=4.0)
    with pytest.raises(ValueError, match="analysis produced 1 chords but 2 windows"):
        evaluate(ChordAnalysis("C major", "C major", (event,)), annotation)


def test_minor_progression_uses_the_harmonic_minor_dominant() -> None:
    parsed = parse_musicxml(FIXTURES / "minor" / "a_minor_progression.musicxml")
    assert parsed.song_score is not None

    analysis = analyze_chords(parsed.song_score)

    assert analysis.tonal_center == "A minor"
    assert [event.symbol for event in analysis.events] == ["Am", "Dm", "E", "Am"]
    assert analysis.events[2].quality == "maj"  # harmonic minor raises the leading tone


def test_format_evaluations_lists_misses() -> None:
    label = WindowLabel(start_beat=0.0, duration=4.0, root_pc=0, quality="maj")
    annotation = Annotation("mismatch", Path("x.musicxml"), "C major", (label,))
    event = ChordEvent(root_pc=7, quality="maj", start_beat=0.0, duration=4.0)
    evaluation = evaluate(ChordAnalysis("C major", "C major", (event,)), annotation)
    text = format_evaluations((evaluation,))
    assert "mismatch" in text
    assert "miss: window 1" in text
    assert evaluation.misses[0].startswith("window 1 @ beat 0")
