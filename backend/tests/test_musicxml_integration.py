"""MusicXML -> SongScore -> accompaniment -> MIDI integration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.music.chord_analysis import UnsupportedHarmonyError
from backend.music.midi_generator import inspect_midi, write_midi
from backend.music.musicxml_parser import parse_musicxml
from backend.music.pipeline import build_score_from_musicxml, generate_from_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def parsed(name: str):
    result = parse_musicxml(FIXTURES / name)
    assert result.errors == ()
    assert result.song_score is not None
    return result.song_score


def test_arrangement_wraps_the_parsed_body_in_intro_and_outro() -> None:
    score = build_score_from_musicxml(parsed("c_major_basic.musicxml"), pattern="arpeggio")

    assert score.arrangement.pattern == "arpeggio"
    assert score.total_bars == 10
    assert [(s.name, s.start_bar, s.end_bar) for s in score.sections] == [
        ("intro", 1, 4),
        ("body", 5, 6),
        ("outro", 7, 10),
    ]
    assert [chord.symbol for chord in score.chords] == [
        "F",
        "G",
        "C",
        "G",
        "C",
        "G",
        "F",
        "G",
        "C",
        "C",
    ]
    assert len(score.tracks) == 2
    assert score.tracks[0].name == "right_hand"
    assert score.tracks[1].name == "left_hand"
    assert all(0.0 <= note.start_beat < score.total_beats for note in score.notes)


def test_parsed_tempo_is_kept_and_tempo_changes_are_shifted_after_the_intro() -> None:
    score = build_score_from_musicxml(parsed("tempo_changes.musicxml"), pattern="block")

    assert [(mark.beat, mark.bpm) for mark in score.tempo_map] == [(0.0, 120.0), (20.0, 60.0)]
    assert score.tempo == 120.0


def test_minor_key_arranging_is_rejected_but_parsing_is_not() -> None:
    score = parsed("a_minor.musicxml")

    with pytest.raises(UnsupportedHarmonyError, match="Unsupported harmony mode: minor key"):
        build_score_from_musicxml(score)


def test_pickup_measures_are_reported_as_unsupported() -> None:
    with pytest.raises(ValueError, match="pickup"):
        build_score_from_musicxml(parsed("pickup.musicxml"))


def test_generate_from_musicxml_writes_a_midi_file(work_dir: Path) -> None:
    build = generate_from_musicxml(
        FIXTURES / "c_major_basic.musicxml",
        pattern="bass_chord",
        render=False,
        midi_dir=work_dir,
        wav_dir=work_dir,
    )

    assert Path(build.midi_path).is_file()
    assert build.wav_path is None

    info = inspect_midi(build.midi_path)
    assert info["track_count"] == 2
    assert info["note_count"] == len(build.score.notes)
    assert info["tempo_bpm"] == 120.0
    assert info["instruments"][0]["name"] == "right_hand"


def test_midi_contains_the_shifted_tempo_change(work_dir: Path) -> None:
    score = build_score_from_musicxml(parsed("tempo_changes.musicxml"), pattern="block")
    midi_path = work_dir / "tempo.mid"

    write_midi(score, midi_path)

    info = inspect_midi(midi_path)
    assert [round(item["time"], 3) for item in info["tempo_changes"]] == [0.0, 10.0]
    assert [item["bpm"] for item in info["tempo_changes"]] == [120.0, 60.0]
