"""Tests for the rule-based chord inference used by the MusicXML integration."""

from __future__ import annotations

from pathlib import Path

from backend.models.song_score import MusicNote
from backend.music.chord_analysis import (
    _bass_note,
    _evidence_window,
    _window_mode,
    analyze_chords,
    infer_chords,
    resolve_key,
    roman_numeral,
)
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"
CHORD_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chords"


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

def test_seventh_chords_are_detected_when_the_seventh_is_spelled() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "major" / "c_major7_progression.musicxml"
    ).song_score
    assert score is not None

    analysis = analyze_chords(score)

    assert [event.symbol for event in analysis.events] == [
        "Cmaj7", "Dm7", "G7", "Cmaj7",
    ]
    assert [event.quality for event in analysis.events] == [
        "maj7", "min7", "dom7", "maj7",
    ]


def test_seventh_chord_first_inversion_follows_the_bass() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "inversions" / "g7_first_inversion.musicxml"
    ).song_score
    assert score is not None

    analysis = analyze_chords(score)

    first = analysis.events[0]
    assert first.symbol == "G7/B"
    assert (first.root_pc, first.quality, first.bass_pc, first.inversion) == (
        7, "dom7", 11, 1,
    )
    assert analysis.events[1].symbol == "G7"


def test_borrowed_chord_stays_inside_the_key() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "borrowed" / "c_major_borrowed.musicxml"
    ).song_score
    assert score is not None

    result = analyze_chords(score)

    assert [event.symbol for event in result.events] == ["C", "Fm", "G", "C"]
    assert result.key_segments == ()
    assert result.warnings == ()


def test_suspended_chords_are_selected_when_they_hide_the_third() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "suspended" / "c_sus.musicxml"
    ).song_score
    assert score is not None

    result = analyze_chords(score)

    assert [event.symbol for event in result.events] == [
        "Csus4", "C", "Gsus4", "G",
    ]
    assert result.key_segments == ()


def test_modulation_is_reported_with_the_new_key() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "modulation" / "c_to_g.musicxml"
    ).song_score
    assert score is not None

    result = analyze_chords(score)

    assert [event.symbol for event in result.events] == [
        "C", "F", "G", "C", "G", "C", "D", "G",
    ]
    assert [segment.tonic for segment in result.key_segments] == [0, 7]
    assert result.key_segments[0].start_beat == 0.0
    assert result.key_segments[1].start_beat == 24.0
    assert result.warnings == ("modulation to G major at beat 24",)



def test_short_passing_note_does_not_define_the_bass() -> None:
    chord = MusicNote(pitch=60, start_beat=0.0, duration=4.0)
    passing = MusicNote(pitch=55, start_beat=3.75, duration=0.25)
    bass = _bass_note([chord, passing], 0.0, 4.0)
    assert bass is not None
    assert bass.pitch == 60


def test_harmonic_minor_requires_a_sustained_leading_tone() -> None:
    short = MusicNote(pitch=56, start_beat=1.0, duration=0.25)
    sustained = MusicNote(pitch=56, start_beat=1.0, duration=1.0)
    assert _window_mode([short], 0.0, 4.0, 9, "natural_minor") == "natural_minor"
    assert _window_mode([sustained], 0.0, 4.0, 9, "natural_minor") == "harmonic_minor"
    assert _window_mode([sustained], 0.0, 4.0, 9, "major") == "major"


def test_two_block_chords_in_one_bar_use_the_first_chord() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "dev" / "dev_two_per_bar_ii_V.musicxml"
    ).song_score
    assert score is not None
    assert [event.symbol for event in analyze_chords(score).events] == [
        "C",
        "G",
        "F",
        "C",
    ]


def test_arpeggio_is_not_split_as_a_block_chord_change() -> None:
    score = parse_musicxml(
        CHORD_FIXTURES / "major" / "c_major7_progression.musicxml"
    ).song_score
    assert score is not None
    assert _evidence_window(
        list(score.performance_notes()), 0.0, 4.0
    ) == (0.0, 4.0)


def test_split_two_chord_bars_emits_explicit_second_events() -> None:
    from backend.music.chord_evaluation import load_annotation
    from backend.music.musicxml_parser import parse_musicxml

    annotation = load_annotation(
        "backend/tests/fixtures/chords/expected/heldout/held_two_per_bar.json"
    )
    parsed = parse_musicxml(annotation.musicxml_path)
    assert parsed.song_score is not None
    analysis = analyze_chords(parsed.song_score, split_two_chord_bars=True)

    assert [event.start_beat for event in analysis.events] == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0]
    assert all(event.duration == 2.0 for event in analysis.events)
    assert [event.symbol for event in analysis.events] == [
        "D",
        "Bm",
        "G",
        "A",
        "D",
        "G",
        "A",
        "D",
    ]


def test_bass_prefers_left_hand_voice_when_present() -> None:
    notes = [
        MusicNote(pitch=48, start_beat=0.0, duration=4.0, voice=0),
        MusicNote(pitch=52, start_beat=0.0, duration=4.0, voice=1),
    ]
    bass = _bass_note(notes, 0.0, 4.0)
    assert bass is not None
    assert bass.pitch == 52
