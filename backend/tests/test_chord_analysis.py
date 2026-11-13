"""Tests for the rule-based chord inference used by the MusicXML integration."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.music.chord_analysis import (
    MINOR_KEY_MESSAGE,
    UnsupportedHarmonyError,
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


def test_minor_key_is_rejected_with_a_clear_message() -> None:
    score = parsed("a_minor.musicxml")

    with pytest.raises(UnsupportedHarmonyError, match="minor key"):
        infer_chords(score)

    assert MINOR_KEY_MESSAGE == "Unsupported harmony mode: minor key"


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
