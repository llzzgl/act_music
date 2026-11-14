"""Tests for key detection and modulation segmentation."""

from __future__ import annotations

from pathlib import Path

from backend.music.key_analysis import (
    detect_key,
    detect_key_in_window,
    detect_key_segments,
    diatonic_share,
    key_fit,
    pitch_class_histogram,
)
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).parent / "fixtures"
MUSICXML = FIXTURES / "musicxml"
CHORDS = FIXTURES / "chords"


def parsed(path: Path):
    result = parse_musicxml(path)
    assert result.errors == ()
    assert result.song_score is not None
    return result.song_score


def test_histogram_weights_notes_by_duration() -> None:
    score = parsed(MUSICXML / "c_major_basic.musicxml")
    notes = list(score.notes)

    histogram = pitch_class_histogram(notes, 0.0, 4.0)

    assert histogram[0] == 1.0  # C4, one beat
    assert histogram[2] == 1.0  # D4, one beat
    assert sum(histogram) == 4.0


def test_diatonic_share_counts_only_scale_tones() -> None:
    in_key = [0.0] * 12
    in_key[0] = in_key[4] = in_key[7] = 1.0
    assert diatonic_share(in_key, 0, "major") == 1.0

    chromatic = [0.0] * 12
    chromatic[0] = chromatic[8] = 1.0  # C and Ab
    assert diatonic_share(chromatic, 0, "major") < 1.0


def test_key_fit_prefers_the_tonic_for_ambiguous_scales() -> None:
    c_major = [0.0] * 12
    for pc in (0, 4, 7, 11):
        c_major[pc] = 1.0

    assert key_fit(c_major, 0, "major") > key_fit(c_major, 9, "natural_minor")


def test_detect_key_reads_the_written_major_key() -> None:
    score = parsed(MUSICXML / "c_major_basic.musicxml")

    guess = detect_key(score)
    assert (guess.tonic, guess.mode) == (0, "major")
    window = detect_key_in_window(list(score.performance_notes()), 0.0, 8.0)
    assert (window.tonic, window.mode) == (0, "major")


def test_detect_key_recovers_a_minor_tonic() -> None:
    score = parsed(MUSICXML / "a_minor.musicxml")

    guess = detect_key(score)
    assert (guess.tonic, guess.mode) == (9, "natural_minor")


def test_one_bar_of_chromaticism_is_not_a_modulation() -> None:
    score = parsed(CHORDS / "borrowed" / "c_major_borrowed.musicxml")

    assert detect_key_segments(score) == ()


def test_suspended_chords_do_not_create_modulations() -> None:
    score = parsed(CHORDS / "suspended" / "c_sus.musicxml")

    assert detect_key_segments(score) == ()


def test_modulation_segment_starts_where_the_leading_tone_appears() -> None:
    score = parsed(CHORDS / "modulation" / "c_to_g.musicxml")

    segments = detect_key_segments(score)

    assert [(segment.start_beat, segment.tonic, segment.mode) for segment in segments] == [
        (0.0, 0, "major"),
        (24.0, 7, "major"),
    ]
    assert segments[0].duration == 24.0
    assert segments[1].duration == 8.0
