"""Tests for independent Score Verification Engine (P0 & P1)."""

from __future__ import annotations

import pytest

from backend.models.score_verification import (
    IssueCategory,
    IssueSeverity,
    VerificationIssue,
    VisualBBox,
    VisualSymbolEvidence,
)
from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    MusicNote,
    Rest,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    with_measure_notes,
)
from backend.omr.duration_validator import DurationValidator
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
    assert not any(it.bar_number == 2 for it in dur_issues)


def test_score_verifier_uses_visual_octave_dots_and_preserves_chromatic_notes() -> None:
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
    assert oct_issues[0].suggested_value == 48
    assert oct_issues[0].bbox is not None
    assert oct_issues[0].bbox.x == 120.0

    revised, diff = apply_verification_decisions(
        sc,
        report.issues,
        selected_values={oct_issues[0].issue_id: 48},
    )
    assert sc.notes[2].pitch == 72
    assert revised.notes[2].pitch == 48
    assert len(diff) == 1
    assert diff[0]["before"] == 72 and diff[0]["after"] == 48


def test_p0_pitch_fix_preserves_rest_gaps_chords_and_cross_bar_notes() -> None:
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=67, start_beat=0.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=62, start_beat=2.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=64, start_beat=3.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=48, start_beat=0.0, duration=6.0, voice=1, voice_id=2),
        MusicNote(pitch=65, start_beat=4.0, duration=2.0, voice=0, voice_id=1),
        MusicNote(pitch=67, start_beat=6.0, duration=2.0, voice=0, voice_id=1),
        MusicNote(pitch=43, start_beat=6.0, duration=2.0, voice=1, voice_id=2),
    )
    rests = (Rest(start_beat=1.0, duration=1.0, voice_id=1),)
    measures = with_measure_notes(
        (
            Measure(measure_number=1, start_beat=0.0, duration=4.0),
            Measure(measure_number=2, start_beat=4.0, duration=4.0),
        ),
        notes,
    )
    sc = SongScore(
        song_id="p0-timeline-safety",
        title="P0 Timeline Safety",
        key="C major",
        tempo=90.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=measures,
        sections=(Section("body", 1, 2),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=2, intro_bars=0, outro_bars=0),
        notes=notes,
        rests=rests,
        metadata={"source_type": "jianpu", "engine": "dolce_jianpu", "base_octave": 4},
    )
    sc.validate()

    # DurationValidator must NOT falsely flag bar 1 or bar 2 (cross-bar 6-beat note + rest gap + chord)
    report = ScoreVerifier().verify(sc, base_octave=4)
    assert not [it for it in report.issues if it.category is IssueCategory.DURATION]

    e4_idx = next(i for i, n in enumerate(sc.measures[0].notes) if n.pitch == 64)
    e4_issue = VerificationIssue(
        issue_id="oct-b1-e4",
        bar_number=1,
        note_index=e4_idx,
        note_start_beat=3.0,
        category=IssueCategory.OCTAVE,
        severity=IssueSeverity.WARNING,
        original_value=64,
        suggested_value=76,
        candidates=(),
        reason="test octave fix",
        evidence_sources=(),
        confidence=0.90,
        auto_applicable=True,
    )
    revised, diff = apply_verification_decisions(sc, [e4_issue], selected_values={"oct-b1-e4": 76})
    assert len(diff) == 1

    # Every single note's start_beat and duration must remain identical!
    orig_sorted = sorted(sc.notes, key=lambda n: (n.start_beat, n.pitch, n.voice))
    rev_sorted = sorted(revised.notes, key=lambda n: (n.start_beat, n.pitch, n.voice))
    for orig_n, rev_n in zip(orig_sorted, rev_sorted):
        assert rev_n.start_beat == pytest.approx(orig_n.start_beat)
        assert rev_n.duration == pytest.approx(orig_n.duration)
        if orig_n.pitch == 64:
            assert rev_n.pitch == 76
        else:
            assert rev_n.pitch == orig_n.pitch


def test_p0_duration_fix_rest_and_per_voice_isolation() -> None:
    # Bar 1: Voice 1 has Rest(0.0, 0.4) + C4(0.4, 0.6) + D4(1.0, 3.0)
    #        Voice 2 has C3(0.0, 2.0) + G2(2.0, 2.0)
    notes = (
        MusicNote(pitch=60, start_beat=0.4, duration=0.6, voice=0, voice_id=1),
        MusicNote(pitch=62, start_beat=1.0, duration=3.0, voice=0, voice_id=1),
        MusicNote(pitch=48, start_beat=0.0, duration=2.0, voice=1, voice_id=2),
        MusicNote(pitch=43, start_beat=2.0, duration=2.0, voice=1, voice_id=2),
    )
    rests = (Rest(start_beat=0.0, duration=0.4, voice_id=1),)
    measures = with_measure_notes((Measure(measure_number=1, start_beat=0.0, duration=4.0),), notes)
    sc = SongScore(
        song_id="p0-rest-voice",
        title="P0 Rest & Voice",
        key="C major",
        tempo=90.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=measures,
        sections=(Section("body", 1, 1),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=1, intro_bars=0, outro_bars=0),
        notes=notes,
        rests=rests,
        metadata={"source_type": "jianpu", "engine": "dolce_jianpu", "base_octave": 4},
    )
    sc.validate()

    report = ScoreVerifier().verify(sc)
    dur_issues = [it for it in report.issues if it.category is IssueCategory.DURATION]
    rest_issue = next(it for it in dur_issues if it.metadata.get("event_kind") == "rest")
    c4_issue = next(it for it in dur_issues if it.metadata.get("event_kind") == "note" and it.note_index == 1)

    assert any(abs(float(c.value) - float(rest_issue.suggested_value)) < 1e-4 for c in rest_issue.candidates)
    assert any(abs(float(c.value) - float(c4_issue.suggested_value)) < 1e-4 for c in c4_issue.candidates)

    revised, diff = apply_verification_decisions(
        sc,
        dur_issues,
        selected_values={
            rest_issue.issue_id: 0.5,
            c4_issue.issue_id: 0.5,
        },
    )
    assert len(diff) == 2
    assert revised.rests[0].duration == pytest.approx(0.5)
    assert revised.rests[0].start_beat == pytest.approx(0.0)
    rev_c4 = next(n for n in revised.notes if n.pitch == 60)
    assert rev_c4.start_beat == pytest.approx(0.5)
    assert rev_c4.duration == pytest.approx(0.5)
    rev_d4 = next(n for n in revised.notes if n.pitch == 62)
    assert rev_d4.start_beat == pytest.approx(1.0)
    rev_c3 = next(n for n in revised.notes if n.pitch == 48)
    rev_g2 = next(n for n in revised.notes if n.pitch == 43)
    assert rev_c3.start_beat == pytest.approx(0.0) and rev_c3.duration == pytest.approx(2.0)
    assert rev_g2.start_beat == pytest.approx(2.0) and rev_g2.duration == pytest.approx(2.0)


def test_p0_duration_validator_6_8_meter_and_score_gap_guard() -> None:
    sc_68 = _make_score([[(60, 1.5), (62, 1.5)]], ts=TimeSignature(6, 8))
    assert not DurationValidator().validate(sc_68)

    sc_ambig = _make_score([[(60, 0.375), (62, 0.625), (64, 1.0), (65, 2.0)]])
    issues = DurationValidator().validate(sc_ambig)
    assert issues
    assert all("beam_score_gap" in it.metadata for it in issues)
