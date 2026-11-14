"""Chord-inference accuracy on the hand-annotated evaluation dataset."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.chord_event import ChordAnalysis, ChordEvent
from backend.music.chord_analysis import (
    MINOR_KEY_MESSAGE,
    UnsupportedHarmonyError,
    analyze_chords,
)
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


def test_dataset_covers_the_three_major_keys() -> None:
    annotations = load_dataset(EXPECTED)
    assert [annotation.name for annotation in annotations] == [
        "c_major_progression",
        "f_major_progression",
        "g_major_cadence",
    ]
    assert all(len(annotation.windows) == 4 for annotation in annotations)
    assert all(annotation.musicxml_path.exists() for annotation in annotations)


def test_hand_checked_labels_are_met() -> None:
    """The labelled set is intentionally simple; any regression must fail here."""
    evaluations = evaluate_dataset(EXPECTED)
    for evaluation in evaluations:
        assert evaluation.windows == 4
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
    # Scores are heuristics; confidence stays None so nothing looks probabilistic.
    assert first.confidence is None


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


def test_minor_dataset_is_rejected_with_an_explicit_message() -> None:
    parsed = parse_musicxml(FIXTURES / "minor" / "a_minor_progression.musicxml")
    assert parsed.song_score is not None
    with pytest.raises(UnsupportedHarmonyError) as excinfo:
        analyze_chords(parsed.song_score)
    assert str(excinfo.value) == MINOR_KEY_MESSAGE
    assert str(excinfo.value) == "Unsupported harmony mode: minor key"


def test_format_evaluations_lists_misses() -> None:
    label = WindowLabel(start_beat=0.0, duration=4.0, root_pc=0, quality="maj")
    annotation = Annotation("mismatch", Path("x.musicxml"), "C major", (label,))
    event = ChordEvent(root_pc=7, quality="maj", start_beat=0.0, duration=4.0)
    evaluation = evaluate(ChordAnalysis("C major", "C major", (event,)), annotation)
    text = format_evaluations((evaluation,))
    assert "mismatch" in text
    assert "miss: window 1" in text
    assert evaluation.misses[0].startswith("window 1 @ beat 0")
