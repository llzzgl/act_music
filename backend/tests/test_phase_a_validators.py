"""Regression tests for Phase A validator improvements."""

from __future__ import annotations

from backend.models.score_verification import (
    EvidenceSource,
    IssueCategory,
    VisualSymbolEvidence,
)
from backend.models.song_score import Measure, MusicNote, SongScore, TempoMark, TimeSignature
from backend.omr.duration_validator import DurationValidator, _interval_union_length
from backend.omr.pitch_validator import PitchValidator
from backend.omr.score_verifier import apply_verification_decisions


def _score_from_notes(
    notes: list[MusicNote],
    *,
    bar_beats: float = 4.0,
    metadata: dict | None = None,
) -> SongScore:
    ts = TimeSignature(numerator=int(bar_beats), denominator=4)
    m = Measure(measure_number=1, start_beat=0.0, duration=bar_beats, time_signature=ts, notes=tuple(notes))
    return SongScore(
        song_id="phase-a-test",
        title="Phase A Test",
        key="C major",
        time_signature=ts,
        tempo=120.0,
        tempo_map=(TempoMark(beat=0.0, bpm=120.0),),
        measures=(m,),
        notes=tuple(notes),
        sections=(),
        chords=(),
        tracks=(),
        arrangement=None,
        metadata=metadata or {"source_type": "jianpu"},
    )


def test_interval_union_avoids_double_counting_overlap():
    # [0, 2) and [1, 3) overlap on [1, 2) => union length is 3.0, not 4.0
    assert _interval_union_length([(0.0, 2.0), (1.0, 3.0)]) == 3.0
    # Disjoint [0, 1) and [2, 3) => 2.0
    assert _interval_union_length([(0.0, 1.0), (2.0, 3.0)]) == 2.0


def test_shared_duration_chord_updates_all_members_together():
    notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=1.0),
        MusicNote(pitch=64, start_beat=0.0, duration=1.0),
        MusicNote(pitch=67, start_beat=0.0, duration=1.0),
        MusicNote(pitch=69, start_beat=1.0, duration=2.0),
    ]
    ev = {
        (1, 0): VisualSymbolEvidence(
            bar_number=1,
            note_index=0,
            estimated_duration=2.0,
            confidence=0.90,
            source_method=EvidenceSource.VISUAL_CV.value,
        )
    }
    score = _score_from_notes(notes, bar_beats=4.0)
    issues = DurationValidator().validate(score, ev)
    chord_issues = [it for it in issues if it.metadata.get("shared_duration")]
    assert chord_issues, "expected a shared-duration chord issue"
    target_issue = chord_issues[0]
    assert sorted(target_issue.metadata["group_note_indices"]) == [0, 1, 2]

    revised, diff = apply_verification_decisions(
        score,
        issues,
        selected_values={target_issue.issue_id: 2.0},
    )
    assert len(diff) == 3
    onset_zero = [n for n in revised.measures[0].notes if abs(n.start_beat - 0.0) < 1e-4]
    assert len(onset_zero) == 3
    assert all(abs(n.duration - 2.0) < 1e-4 for n in onset_zero)


def test_mixed_duration_onset_never_auto_applies():
    notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=1.0),
        MusicNote(pitch=64, start_beat=0.0, duration=1.0),
        MusicNote(pitch=67, start_beat=0.0, duration=0.5),
        MusicNote(pitch=69, start_beat=1.0, duration=2.0),
    ]
    score = _score_from_notes(notes, bar_beats=4.0)
    issues = DurationValidator().validate(score)
    mixed = [it for it in issues if it.metadata.get("mixed_onset_durations")]
    assert mixed, "expected mixed_onset_durations metadata flag"
    assert all(not it.auto_applicable for it in mixed)


def test_preserve_start_strategy_keeps_following_onsets():
    notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=1.0),
        MusicNote(pitch=62, start_beat=1.0, duration=1.0),
    ]
    score = _score_from_notes(notes, bar_beats=4.0)
    issues = DurationValidator().validate(score)
    first_issue = next(it for it in issues if it.note_index == 0)

    revised, _ = apply_verification_decisions(
        score,
        issues,
        selected_values={first_issue.issue_id: 2.0},
        shift_strategy="preserve_start",
    )
    assert revised.measures[0].notes[0].duration == 2.0
    assert revised.measures[0].notes[1].start_beat == 1.0


def test_pitch_validator_blocks_auto_fix_when_base_octave_unconfirmed():
    note = MusicNote(pitch=60, start_beat=0.0, duration=1.0)
    ev = {
        (1, 0): VisualSymbolEvidence(
            bar_number=1,
            note_index=0,
            octave_dots_above=1,
            octave_dots_below=0,
            octave_dot_status="detected",
            confidence=0.92,
            source_method=EvidenceSource.VISUAL_CV.value,
        )
    }

    # Unknown base octave => never auto-applicable
    score_unknown = _score_from_notes([note], metadata={"source_type": "jianpu"})
    unknown_issues = PitchValidator().validate(score_unknown, ev)
    oct_unknown = [it for it in unknown_issues if it.category is IssueCategory.OCTAVE]
    assert oct_unknown
    assert oct_unknown[0].metadata["base_octave_status"] == "unknown"
    assert oct_unknown[0].auto_applicable is False

    # Confirmed base octave => auto-applicable allowed for high-confidence visual evidence
    score_confirmed = _score_from_notes(
        [note],
        metadata={"source_type": "jianpu", "base_octave": 4, "base_octave_status": "confirmed"},
    )
    confirmed_issues = PitchValidator().validate(score_confirmed, ev)
    oct_confirmed = [it for it in confirmed_issues if it.category is IssueCategory.OCTAVE]
    assert oct_confirmed
    assert oct_confirmed[0].metadata["base_octave_status"] == "confirmed"
    assert oct_confirmed[0].auto_applicable is True
