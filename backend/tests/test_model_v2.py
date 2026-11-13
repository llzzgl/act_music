"""Tests for the phase 2 SongScore model (global timeline, ties, parts)."""

from __future__ import annotations

from dataclasses import replace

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
    measure_at_beat,
    notes_by_measure,
    with_measure_notes,
)


def _score(
    notes: list[MusicNote],
    *,
    measures: tuple[Measure, ...] | None = None,
) -> SongScore:
    built = measures if measures is not None else notes_by_measure(notes, 4.0, 2)
    return SongScore(
        song_id="model-test",
        title="Model test",
        key="C major",
        tempo=120.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(beat=0.0, bpm=120.0),),
        measures=built,
        sections=(Section("song", 1, len(built)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(
            pattern="none",
            intro_bars=0,
            body_bars=len(built),
            outro_bars=0,
        ),
        notes=tuple(notes),
    )


def test_note_carries_part_staff_and_voice() -> None:
    note = MusicNote(pitch=60, start_beat=0.0, duration=1.0, part_id="P1", staff_id=2, voice_id=3)

    assert note.end_beat == 1.0
    assert note.part_id == "P1"
    assert note.staff_id == 2
    assert note.voice_id == 3
    assert note.tie is TieState.NONE


def test_tie_state_parses_strings_and_rejects_unknown_values() -> None:
    assert MusicNote(60, 0.0, 1.0, tie="start").tie is TieState.START
    assert TieState.parse("STOP") is TieState.STOP
    with pytest.raises(ValueError):
        MusicNote(60, 0.0, 1.0, tie="sideways")


def test_note_may_cross_the_bar_line() -> None:
    note = MusicNote(pitch=60, start_beat=3.0, duration=2.0)
    score = _score([note])

    score.validate()
    assert score.measures[0].notes == (note,)
    assert score.measures[1].notes == ()
    assert measure_at_beat(score.measures, 4.5).measure_number == 2


def test_measure_timeline_must_be_contiguous() -> None:
    note = MusicNote(pitch=60, start_beat=0.0, duration=1.0)
    measures = (Measure(1, 0.0, 4.0, (note,)), Measure(2, 5.0, 4.0))

    with pytest.raises(ValueError, match="does not follow"):
        _score([note], measures=measures).validate()


def test_global_notes_must_match_measure_notes() -> None:
    note = MusicNote(pitch=60, start_beat=0.0, duration=1.0)
    score = replace(_score([note]), notes=())

    with pytest.raises(ValueError, match="notes"):
        score.validate()


def test_measure_may_not_be_longer_than_its_time_signature() -> None:
    note = MusicNote(pitch=60, start_beat=0.0, duration=1.0)
    measure = Measure(1, 0.0, 5.0, (note,), time_signature=TimeSignature(4, 4))

    with pytest.raises(ValueError, match="exceeds its time signature"):
        _score([note], measures=(measure,)).validate()


def test_performance_notes_merge_a_tie_chain() -> None:
    first = MusicNote(60, 0.0, 2.0, tie=TieState.START)
    second = MusicNote(60, 2.0, 2.0, tie=TieState.STOP)
    score = _score([first, second])

    merged = score.performance_notes()

    assert len(merged) == 1
    assert merged[0].start_beat == 0.0
    assert merged[0].duration == 4.0
    assert merged[0].tie is TieState.NONE


def test_performance_notes_keep_unmatched_tie_start() -> None:
    note = MusicNote(60, 0.0, 2.0, tie=TieState.START)

    merged = _score([note]).performance_notes()

    assert len(merged) == 1
    assert merged[0].tie is TieState.START


def test_performance_notes_do_not_merge_gapped_notes() -> None:
    first = MusicNote(60, 0.0, 2.0, tie=TieState.START)
    second = MusicNote(60, 3.0, 1.0, tie=TieState.STOP)

    assert len(_score([first, second]).performance_notes()) == 2


def test_with_measure_notes_buckets_crossing_note_by_its_start() -> None:
    crossing = MusicNote(60, 3.0, 3.0)
    plain = MusicNote(67, 4.0, 1.0)
    measures = with_measure_notes(
        (Measure(1, 0.0, 4.0), Measure(2, 4.0, 4.0)),
        [crossing, plain],
    )

    assert measures[0].notes == (crossing,)
    assert measures[1].notes == (plain,)
