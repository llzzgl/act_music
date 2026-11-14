"""Tests for the rule-based chord inference used by the MusicXML integration."""

from __future__ import annotations

from pathlib import Path

from backend.music.chord_analysis import (
    analyze_chords,
    infer_chords,
    resolve_key,
    roman_numeral,
)
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def parsed(name: str):
    result = parse_musicxml(FIXTURES / name)
    assert result.errors == ()
    assert result.song_score is not None
    return result.song_score


def test_c_major_scale_is_harmonised_as_tonic_then_dominant() -> None:
    score = parsed("c_major_basic.musicxml")

    chords = infer_chords(score)

    assert [chord.symbol for chord in chords] == ["C", "G"]
    assert [chord.start_beat for chord in chords] == [0.0, 4.0]
    assert all(chord.duration == 4.0 for chord in chords)


def test_chords_match_the_inferred_key() -> None:
    score = parsed("accidentals.musicxml")

    chords = infer_chords(score)

    assert len(chords) == 2
    assert all(chord.root_pc in {7, 2, 4, 11, 9, 0, 5} for chord in chords)


def test_minor_key_is_analysed_in_minor_mode() -> None:
    score = parsed("a_minor.musicxml")

    chords = infer_chords(score)

    assert [chord.root_pc for chord in chords] == [9, 4]
    assert chords[0].quality == "min"
    analysis = analyze_chords(score)
    assert analysis.tonal_center == "A minor"


def test_first_inversion_is_detected_from_the_bass() -> None:
    score = parsed("c_over_e.musicxml")

    analysis = analyze_chords(score)

    event = analysis.events[0]
    assert event.symbol == "C/E"
    assert event.root_pc == 0
    assert event.bass_pc == 4
    assert event.inversion == 1
    assert event.candidates[0].symbol == "C/E"


def test_resolve_key_reads_the_key_event() -> None:
    assert resolve_key(parsed("c_major_basic.musicxml")) == (0, "major")
    assert resolve_key(parsed("accidentals.musicxml")) == (7, "major")


def test_roman_numerals_cover_the_diatonic_degrees() -> None:
    assert [roman_numeral(degree) for degree in range(1, 8)] == [
        "I",
        "II",
        "III",
        "IV",
        "V",
        "VI",
        "VII",
    ]
