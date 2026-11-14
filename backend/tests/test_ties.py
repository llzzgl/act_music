"""Tie-chain boundaries for :meth:`SongScore.performance_notes`."""

from __future__ import annotations

import pytest

from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TieState,
    TimeSignature,
    with_measure_notes,
)


def make_score(notes: list[MusicNote]) -> SongScore:
    measures = (
        Measure(measure_number=1, start_beat=0.0, duration=4.0),
        Measure(measure_number=2, start_beat=4.0, duration=4.0),
    )
    return SongScore(
        song_id="tie-test",
        title="tie-test",
        key="C",
        tempo=120.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 120.0),),
        measures=with_measure_notes(measures, notes),
        sections=(Section("song", 1, 2),),
        chords=(),
        tracks=(),
        notes=tuple(notes),
        arrangement=ArrangementConfig(
            pattern="none", intro_bars=0, body_bars=2, outro_bars=0
        ),
    )


def note(pitch: int = 60, start: float = 0.0, duration: float = 1.0, **kwargs) -> MusicNote:
    return MusicNote(pitch=pitch, start_beat=start, duration=duration, **kwargs)


def test_start_then_stop_is_merged() -> None:
    score = make_score([note(tie=TieState.START), note(start=1.0, tie=TieState.STOP)])
    merged = score.performance_notes()
    assert len(merged) == 1
    assert merged[0].start_beat == 0.0
    assert merged[0].duration == pytest.approx(2.0)
    assert merged[0].tie is TieState.NONE


def test_start_continue_stop_is_one_note() -> None:
    score = make_score(
        [
            note(tie=TieState.START),
            note(start=1.0, tie=TieState.CONTINUE),
            note(start=2.0, tie=TieState.STOP),
        ]
    )
    merged = score.performance_notes()
    assert len(merged) == 1
    assert merged[0].duration == pytest.approx(3.0)


def test_adjacent_notes_without_ties_are_not_merged() -> None:
    score = make_score([note(), note(start=1.0)])
    assert len(score.performance_notes()) == 2


def test_pitch_change_across_tie_warns_and_does_not_merge() -> None:
    score = make_score([note(tie=TieState.START), note(pitch=62, start=1.0, tie=TieState.STOP)])
    warnings: list[str] = []
    merged = score.performance_notes(warnings)
    assert len(merged) == 2
    assert any("no matching continuation" in item for item in warnings)
    assert any("no matching start" in item for item in warnings)


def test_same_pitch_in_different_voices_is_not_merged() -> None:
    score = make_score(
        [
            note(voice_id=1, tie=TieState.START),
            note(start=1.0, voice_id=2, tie=TieState.STOP),
        ]
    )
    warnings: list[str] = []
    merged = score.performance_notes(warnings)
    assert len(merged) == 2
    assert len(warnings) == 2


def test_time_gap_breaks_the_tie() -> None:
    score = make_score(
        [
            note(tie=TieState.START),
            note(start=2.0, tie=TieState.STOP),
        ]
    )
    warnings: list[str] = []
    merged = score.performance_notes(warnings)
    assert len(merged) == 2
    assert any("no matching continuation" in item for item in warnings)


def test_unclosed_tie_keeps_the_note_and_warns() -> None:
    score = make_score([note(tie=TieState.START)])
    warnings: list[str] = []
    merged = score.performance_notes(warnings)
    assert len(merged) == 1
    assert merged[0].tie is TieState.START
    assert warnings
