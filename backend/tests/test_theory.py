"""Music theory primitives."""

from __future__ import annotations

import pytest

from backend.music.theory import (
    chord_bass_pc,
    chord_pitches,
    chord_symbol,
    diatonic_chord,
    diatonic_seventh,
    diatonic_sevenths,
    diatonic_triads,
    key_fifths,
    key_pitch_class,
    major_scale,
    midi_pitch,
    parse_chord,
    pitch_class,
    scale_pitch_classes,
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


def test_natural_minor_triads_in_a_minor() -> None:
    symbols = [diatonic_chord(9, degree, mode="natural_minor").symbol for degree in range(1, 8)]
    assert symbols == ["Am", "Bdim", "C", "Dm", "Em", "F", "G"]


def test_harmonic_minor_raises_the_dominant_and_leading_tone() -> None:
    symbols = [diatonic_chord(9, degree, mode="harmonic_minor").symbol for degree in range(1, 8)]
    assert symbols == ["Am", "Bdim", "Caug", "Dm", "E", "F", "G#dim"]
    assert diatonic_chord(9, 5, mode="harmonic_minor").quality == "maj"


def test_minor_scale_pitch_classes() -> None:
    assert scale_pitch_classes(9, "natural_minor") == (9, 11, 0, 2, 4, 5, 7)
    assert scale_pitch_classes(9, "harmonic_minor") == (9, 11, 0, 2, 4, 5, 8)


def test_inverted_chords_rotate_the_voicing() -> None:
    assert chord_pitches(0, "maj", 4, inversion=1) == [64, 67, 72]
    assert chord_pitches(0, "maj", 4, inversion=2) == [67, 72, 76]
    assert chord_bass_pc(0, "maj", 1) == 4
    assert chord_symbol(0, "maj", 1) == "C/E"


def test_key_signature_count_matches_the_key() -> None:
    assert key_fifths(0) == 0
    assert key_fifths(7) == 1
    assert key_fifths(5) == -1
    assert key_fifths(9, "minor") == 0
    assert key_fifths(4, "natural_minor") == 1
    assert key_fifths(2, "harmonic_minor") == -1


def test_diatonic_triads_helper_returns_seven_chords() -> None:
    triads = diatonic_triads(0)
    assert len(triads) == 7
    assert triads[0].symbol == "C"
    assert triads[-1].quality == "dim"

def test_parse_seventh_chord_symbols() -> None:
    assert (parse_chord("Cmaj7").root_pc, parse_chord("Cmaj7").quality) == (0, "maj7")
    assert (parse_chord("G7").root_pc, parse_chord("G7").quality) == (7, "dom7")
    assert (parse_chord("Dm7").root_pc, parse_chord("Dm7").quality) == (2, "min7")
    assert (parse_chord("Bm7b5").root_pc, parse_chord("Bm7b5").quality) == (11, "m7b5")


def test_diatonic_sevenths_in_c_major() -> None:
    sevenths = diatonic_sevenths(0, mode="major")

    assert [chord.quality for chord in sevenths if chord is not None] == [
        "maj7", "min7", "min7", "maj7", "dom7", "min7", "m7b5",
    ]
    assert [chord.symbol for chord in sevenths if chord is not None] == [
        "Cmaj7", "Dm7", "Em7", "Fmaj7", "G7", "Am7", "Bm7b5",
    ]


def test_harmonic_minor_skips_unsupported_seventh_qualities() -> None:
    assert diatonic_seventh(9, 3, mode="harmonic_minor") is None
    assert diatonic_seventh(9, 5, mode="harmonic_minor").quality == "dom7"
    assert diatonic_seventh(9, 7, mode="harmonic_minor") is None


def test_seventh_chord_inversions_and_slash_symbol() -> None:
    assert chord_pitches(0, "maj7", 4) == [60, 64, 67, 71]
    assert chord_pitches(0, "maj7", 4, inversion=3) == [71, 72, 76, 79]
    assert chord_bass_pc(0, "maj7", 1) == 4
    assert chord_bass_pc(0, "maj7", 3) == 11
    assert chord_symbol(7, "dom7", 1) == "G7/B"


def test_suspended_and_augmented_chords_parse_and_voice() -> None:
    assert parse_chord("Csus4").quality == "sus4"
    assert parse_chord("Gsus2").quality == "sus2"
    assert parse_chord("Caug").quality == "aug"

    assert chord_pitches(0, "sus2", 4) == [60, 62, 67]
    assert chord_pitches(0, "sus4", 4) == [60, 65, 67]
    assert chord_pitches(0, "aug", 4) == [60, 64, 68]
    assert chord_symbol(0, "sus4") == "Csus4"
    assert chord_symbol(0, "aug") == "Caug"

