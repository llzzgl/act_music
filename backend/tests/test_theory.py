"""Music theory primitives."""

from __future__ import annotations

import pytest

from backend.music.theory import (
    chord_pitches,
    chord_symbol,
    diatonic_chord,
    key_pitch_class,
    major_scale,
    midi_pitch,
    parse_chord,
    pitch_class,
)


def test_c_major_scale_pitches() -> None:
    assert major_scale(0, 4) == [60, 62, 64, 65, 67, 69, 71, 72]


def test_g_major_scale_has_f_sharp() -> None:
    assert major_scale(7, 4) == [67, 69, 71, 72, 74, 76, 78, 79]


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("C", [60, 64, 67]),
        ("F", [65, 69, 72]),
        ("G", [67, 71, 74]),
        ("Am", [69, 72, 76]),
    ],
)
def test_basic_chords_in_root_position(symbol: str, expected: list[int]) -> None:
    spec = parse_chord(symbol)
    assert chord_pitches(spec.root_pc, spec.quality, 4) == expected


@pytest.mark.parametrize(
    ("symbol", "root_pc", "quality"),
    [
        ("C", 0, "maj"),
        ("Am", 9, "min"),
        ("G7", 7, "dom7"),
        ("F#m7", 6, "min7"),
        ("Bbdim", 10, "dim"),
        ("Caug", 0, "aug"),
        ("Cmaj7", 0, "maj7"),
    ],
)
def test_parse_chord_symbols(symbol: str, root_pc: int, quality: str) -> None:
    spec = parse_chord(symbol)
    assert spec.root_pc == root_pc
    assert spec.quality == quality


def test_chord_intervals() -> None:
    assert parse_chord("C").intervals == (0, 4, 7)
    assert parse_chord("Am").third_interval == 3
    assert parse_chord("G7").seventh_interval == 10


@pytest.mark.parametrize("symbol", ["H", "C$", "a minor", "", "C##"])
def test_invalid_chord_symbols(symbol: str) -> None:
    with pytest.raises(ValueError):
        parse_chord(symbol)


def test_chord_symbol_round_trip() -> None:
    assert chord_symbol(9, "min") == "Am"
    assert chord_symbol(0, "maj") == "C"
    assert parse_chord("Am").symbol == "Am"


def test_diatonic_triads_in_c_major() -> None:
    symbols = [diatonic_chord(0, degree).symbol for degree in range(1, 8)]
    assert symbols == ["C", "Dm", "Em", "F", "G", "Am", "Bdim"]


def test_key_pitch_class() -> None:
    assert key_pitch_class("C") == 0
    assert key_pitch_class("G") == 7
    assert key_pitch_class("F") == 5


def test_minor_keys_are_rejected_explicitly() -> None:
    with pytest.raises(ValueError, match="minor key"):
        key_pitch_class("Am")


def test_midi_pitch_middle_c() -> None:
    assert midi_pitch(0, 4) == 60
    assert midi_pitch(9, 3) == 57


def test_midi_pitch_out_of_range() -> None:
    with pytest.raises(ValueError):
        midi_pitch(0, 11)


def test_pitch_class_accepts_flats() -> None:
    assert pitch_class("Bb") == 10
    assert pitch_class("C#") == 1
