"""Intro and outro generation: harmony derived from the song key."""

from __future__ import annotations

import pytest

from backend.music.section_generator import build_chords, build_intro, build_outro


def test_c_major_intro_turnaround() -> None:
    chords = build_intro(0)
    assert [chord.symbol for chord in chords] == ["F", "G", "C", "G"]
    assert [chord.start_beat for chord in chords] == [0.0, 4.0, 8.0, 12.0]
    assert [chord.duration for chord in chords] == [4.0] * 4
    assert chords[-1].symbol == "G"  # dominant resolves into the body


def test_c_major_outro_cadence() -> None:
    chords = build_outro(0)
    assert [chord.symbol for chord in chords] == ["F", "G", "C", "C"]
    assert [chord.start_beat for chord in chords] == [0.0, 4.0, 8.0, 12.0]
    assert chords[-1].root_pc == 0


def test_intro_follows_the_key_not_the_body_progression() -> None:
    c_major = [chord.symbol for chord in build_intro(0)]
    g_major = [chord.symbol for chord in build_intro(7)]
    d_major = [chord.symbol for chord in build_intro(2)]

    assert c_major == ["F", "G", "C", "G"]
    assert g_major == ["C", "D", "G", "D"]
    assert d_major == ["G", "A", "D", "A"]
    assert c_major != g_major


def test_outro_ends_on_the_tonic_in_other_keys() -> None:
    assert [chord.symbol for chord in build_outro(7)] == ["C", "D", "G", "G"]
    assert build_outro(7)[-1].root_pc == 7


def test_zero_bars_produces_nothing() -> None:
    assert build_intro(0, bars=0) == []
    assert build_outro(0, bars=0) == []


def test_longer_sections_stay_in_key_and_end_correctly() -> None:
    intro = build_intro(0, bars=6, bar_beats=4.0, start_beat=0.0)
    assert len(intro) == 6
    assert intro[-1].symbol == "G"
    assert intro[-1].start_beat == 20.0

    outro = build_outro(0, bars=6, bar_beats=4.0, start_beat=24.0)
    assert len(outro) == 6
    assert outro[-1].symbol == "C"
    assert outro[-1].start_beat == 44.0


def test_three_four_bars_respect_the_bar_length() -> None:
    chords = build_intro(0, bars=4, bar_beats=3.0, start_beat=1.0)
    assert [chord.start_beat for chord in chords] == [1.0, 4.0, 7.0, 10.0]
    assert all(chord.duration == 3.0 for chord in chords)


def test_intro_and_outro_follow_the_minor_key() -> None:
    intro = build_intro(9, bars=4, bar_beats=4.0, mode="natural_minor")
    outro = build_outro(9, bars=4, bar_beats=4.0, mode="natural_minor")

    assert [chord.symbol for chord in intro] == ["Dm", "Em", "Am", "Em"]
    assert [chord.symbol for chord in outro] == ["Dm", "Em", "Am", "Am"]


def test_harmonic_minor_intro_uses_a_major_dominant() -> None:
    intro = build_intro(9, bars=4, bar_beats=4.0, mode="harmonic_minor")

    assert intro[1].symbol == "E"
    assert intro[1].quality == "maj"


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported mode"):
        build_intro(0, mode="dorian")


def test_invalid_arguments_are_rejected() -> None:
    with pytest.raises(ValueError):
        build_intro(0, bars=-1)
    with pytest.raises(ValueError):
        build_intro(0, bar_beats=0.0)
    with pytest.raises(ValueError):
        build_chords(0, [1], bars=1, bar_beats=4.0, start_beat=-1.0, final_degree=1)
    with pytest.raises(ValueError):
        build_chords(0, [9], bars=1, bar_beats=4.0, start_beat=0.0, final_degree=1)
