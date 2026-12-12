"""Tests for independent Score Verification Engine (P1)."""

from __future__ import annotations

import pytest

from backend.models.score_verification import (
    IssueCategory,
    VisualBBox,
    VisualSymbolEvidence,
)
from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    with_measure_notes,
)
from backend.omr.score_verifier import ScoreVerifier, apply_verification_decisions


def _make_score(notes_per_bar: list[list[tuple[int, float]]], ts: TimeSignature = TimeSignature(4, 4)) -> SongScore:
    measures: list[Measure] = []
    all_notes: list[MusicNote] = []
    cursor = 0.0
    for b_idx, bar_spec in enumerate(notes_per_bar, start=1):
        b_start = cursor
        for pitch, dur in bar_spec:
            all_notes.append(MusicNote(pitch=pitch, start_beat=cursor, duration=dur))
            cursor += dur
        measures.append(Measure(measure_number=b_idx, start_beat=b_start, duration=ts.bar_beats))
    sc = SongScore(
        song_id="test-verify-1",
        title="Verify Test",
        key="C major",
        tempo=90.0,
        time_signature=ts,
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=with_measure_notes(tuple(measures), tuple(all_notes)),
        sections=(Section("body", 1, len(measures)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=len(measures), intro_bars=0, outro_bars=0),
        notes=tuple(all_notes),
        metadata={"source_type": "jianpu", "engine": "dolce_jianpu", "base_octave": 4},
    )
    sc.validate()
    return sc


def test_score_verifier_detects_internal_rhythm_and_protects_triplets() -> None:
    # Bar 1: valid total (4.0) but impossible 0.375/0.625 internal split
    # Bar 2: valid triplet (1/3 + 1/3 + 1/3) + 1.0 + 2.0
    sc = _make_score(
        [
            [(60, 0.375), (62, 0.625), (64, 1.0), (65, 2.0)],
            [(67, 1.0 / 3.0), (69, 1.0 / 3.0), (67, 1.0 / 3.0), (64, 1.0), (60, 2.0)],
        ]
    )
    verifier = ScoreVerifier()
    report = verifier.verify(sc)
    dur_issues = [it for it in report.issues if it.category is IssueCategory.DURATION]
    assert any(it.bar_number == 1 for it in dur_issues)
    # Triplet notes in bar 2 must NOT be flagged or broken
    assert not any(it.bar_number == 2 for it in dur_issues)


def test_score_verifier_uses_visual_octave_dots_and_preserves_chromatic_notes() -> None:
    # Note 1 is C#5 (73) chromatic — must NOT be forced to C5/D5.
    # Note 2 is C5 (72) while visual CV shows 1 octave dot below -> should flag OCTAVE issue
    sc = _make_score(
        [
            [(60, 1.0), (73, 1.0), (72, 1.0), (60, 1.0)],
        ]
    )
    visual_ev = {
        (1, 2): VisualSymbolEvidence(
            bar_number=1,
            note_index=2,
            score_type="jianpu",
            digit_box=VisualBBox(120.0, 50.0, 14.0, 20.0),
            octave_dots_below=1,
            confidence=0.90,
            source_method="ocr_symbol_box",
        )
    }
    report = ScoreVerifier().verify(sc, precomputed_visual_evidence=visual_ev, base_octave=4)
    oct_issues = [it for it in report.issues if it.category is IssueCategory.OCTAVE]
    assert len(oct_issues) == 1
    assert oct_issues[0].note_index == 2
    assert oct_issues[0].suggested_value == 48  # base_octave 4 tonic C4=60, 1 dot below -> 48
    assert oct_issues[0].bbox is not None
    assert oct_issues[0].bbox.x == 120.0

    # Apply decision non-destructively
    revised, diff = apply_verification_decisions(
        sc,
        report.issues,
        selected_values={oct_issues[0].issue_id: 48},
    )
    assert sc.notes[2].pitch == 72  # Original untouched
    assert revised.notes[2].pitch == 48
    assert len(diff) == 1
    assert diff[0]["before"] == 72 and diff[0]["after"] == 48
