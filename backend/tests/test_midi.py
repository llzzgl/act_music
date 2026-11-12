"""MIDI serialization: pretty_midi round-trip and mido byte-level checks."""

from __future__ import annotations

from pathlib import Path

import mido
import pytest

from backend.music.midi_generator import inspect_midi, write_midi
from backend.music.pipeline import PocConfig, build_score


def test_written_midi_matches_the_score(work_dir: Path) -> None:
    score = build_score(PocConfig(pattern="block"))
    path = write_midi(score, work_dir / "block.mid")

    assert path.is_file()
    assert path.stat().st_size > 200

    info = inspect_midi(path)
    assert info["track_count"] == 2
    assert info["note_count"] == len(score.notes)
    assert info["resolution"] == 480
    assert info["tempo_bpm"] == pytest.approx(80.0)
    assert info["duration_seconds"] == pytest.approx(48.0, abs=0.01)
    assert info["min_pitch"] == 36
    assert [i["name"] for i in info["instruments"]] == ["right_hand", "left_hand"]
    assert [i["program"] for i in info["instruments"]] == [0, 0]


def test_mido_can_parse_the_file_and_channels_are_separated(work_dir: Path) -> None:
    score = build_score(PocConfig(pattern="arpeggio"))
    path = write_midi(score, work_dir / "arpeggio.mid")

    midi = mido.MidiFile(path)
    assert midi.type == 1
    assert len(midi.tracks) == 3  # conductor track + right hand + left hand

    tempos = [msg.tempo for msg in midi.tracks[0] if msg.type == "set_tempo"]
    assert tempos[0] == mido.bpm2tempo(80)

    channels: set[int] = set()
    note_on = 0
    note_off = 0
    for track in midi.tracks[1:]:
        for msg in track:
            if msg.type == "program_change":
                assert msg.program == 0
                channels.add(msg.channel)
            elif msg.type == "note_on" and msg.velocity > 0:
                note_on += 1
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                note_off += 1

    assert channels == {0, 1}
    assert note_on == len(score.notes)
    assert note_off == note_on


def test_midi_file_length_follows_tempo(work_dir: Path) -> None:
    score = build_score(PocConfig(pattern="bass_chord", tempo=60.0))
    path = write_midi(score, work_dir / "slow.mid")

    midi = mido.MidiFile(path)
    assert midi.length == pytest.approx(64.0, abs=0.1)


def test_writer_creates_missing_directories(work_dir: Path) -> None:
    score = build_score(PocConfig(pattern="block"))
    nested = work_dir / "a" / "b" / "song.mid"
    write_midi(score, nested)
    assert nested.is_file()


def test_inspect_midi_rejects_missing_file(work_dir: Path) -> None:
    with pytest.raises(FileNotFoundError):
        inspect_midi(work_dir / "does-not-exist.mid")
