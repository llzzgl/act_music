"""Parser tests against the hand-checked MusicXML fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.song_score import TieState
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def parse(name: str):
    return parse_musicxml(FIXTURES / name)


def pitches(score) -> list[int]:
    return [note.pitch for note in score.notes]


def test_c_major_basic_notes_and_metadata() -> None:
    result = parse("c_major_basic.musicxml")

    assert result.errors == ()
    score = result.song_score
    assert score is not None
    assert score.key == "C major"
    assert score.tempo == 120.0
    assert score.time_signature == score.time_signature_events[0].time_signature
    assert len(score.measures) == 2
    assert pitches(score) == [60, 62, 64, 65, 67, 69, 71, 72]
    assert [note.start_beat for note in score.notes] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert all(note.duration == 1.0 for note in score.notes)
    assert result.statistics.note_count == 8
    assert result.statistics.rest_count == 0
    assert score.tracks == ()
    assert score.arrangement.pattern == "none"


def test_rests_and_dotted_note() -> None:
    result = parse("rests_dotted.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert [(rest.start_beat, rest.duration) for rest in score.rests] == [(4.0, 2.0), (6.0, 1.0)]
    assert [note.pitch for note in score.notes] == [60, 64, 67, 69]
    assert score.notes[1].duration == 3.0
    assert [note.start_beat for note in score.notes] == [0, 1, 7, 7.5]


def test_accidentals_follow_the_key_signature() -> None:
    result = parse("accidentals.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert score.key == "G major"
    assert pitches(score) == [67, 69, 71, 72, 74, 78, 77, 79]


@pytest.mark.parametrize("name,bar_beats", [("time_3_4.musicxml", 3.0), ("time_6_8.musicxml", 3.0)])
def test_time_signatures_change_the_bar_length(name: str, bar_beats: float) -> None:
    result = parse(name)
    score = result.song_score

    assert result.errors == ()
    assert score.time_signature.bar_beats == bar_beats
    assert score.measures[1].start_beat == bar_beats
    assert score.total_beats == 2 * bar_beats


def test_grand_staff_merges_staves_into_one_part() -> None:
    result = parse("grand_staff.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert len(score.parts) == 1
    part = score.parts[0]
    assert part.part_id == "P1"
    assert part.name == "Piano"
    assert set(part.staff_ids) == {1, 2}

    placement = {(note.pitch, note.start_beat, note.staff_id) for note in score.notes}
    assert (48, 0.0, 2) in placement
    assert (72, 0.0, 1) in placement
    assert (53, 4.0, 2) in placement
    assert len(score.notes) == 8


def test_tie_across_the_bar_line_becomes_one_sounding_note() -> None:
    result = parse("tie_across_bar.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert len(score.notes) == 2
    assert score.notes[0].tie is TieState.START
    assert score.notes[1].tie is TieState.STOP
    merged = score.performance_notes()
    assert len(merged) == 1
    assert merged[0].start_beat == 0.0
    assert merged[0].duration == 8.0


def test_minor_key_is_parsed_without_error() -> None:
    result = parse("a_minor.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert score.key == "A minor"
    assert score.key_event is not None
    assert score.key_event.mode == "minor"
    assert score.key_event.tonic == 9
    assert pitches(score) == [69, 71, 72, 74, 76]


def test_tempo_changes_are_kept_in_the_tempo_map() -> None:
    result = parse("tempo_changes.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert [(mark.beat, mark.bpm) for mark in score.tempo_map] == [(0.0, 120.0), (4.0, 60.0)]


def test_pickup_measure_keeps_its_own_length_and_source_number() -> None:
    result = parse("pickup.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert len(score.measures) == 2
    assert score.measures[0].duration == 1.0
    assert score.measures[0].source_measure_number == 0
    assert score.measures[1].start_beat == 1.0
    assert score.notes[0].start_beat == 0.0
    assert score.notes[1].start_beat == 1.0


def test_triplets_keep_fractional_durations() -> None:
    result = parse("triplets.musicxml")
    score = result.song_score

    assert result.errors == ()
    assert [round(note.duration, 6) for note in score.notes[:3]] == [round(1 / 3, 6)] * 3
    assert [round(note.start_beat, 6) for note in score.notes[:3]] == [0.0, round(1 / 3, 6), round(2 / 3, 6)]


def test_missing_file_reports_an_error_instead_of_raising() -> None:
    result = parse_musicxml(FIXTURES / "missing.musicxml")

    assert result.song_score is None
    assert result.errors and "not found" in result.errors[0]
    assert result.statistics.measure_count == 0
