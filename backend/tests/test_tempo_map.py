"""Tempo-map arithmetic and MIDI tempo-map round-trips."""

from __future__ import annotations

from pathlib import Path

import mido
import pytest

from backend.models.song_score import TempoMark
from backend.music.midi_generator import write_midi
from backend.music.musicxml_parser import parse_musicxml
from backend.music.pipeline import build_score_from_musicxml
from backend.music.tempo_map import (
    TempoMap,
    beat_to_tick,
    tempo_to_microseconds,
    tick_to_beat,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def test_from_marks_sorts_and_rejects_invalid_maps() -> None:
    tempo_map = TempoMap.from_marks([TempoMark(8.0, 90.0), TempoMark(0.0, 120.0)])
    assert [mark.beat for mark in tempo_map.marks] == [0.0, 8.0]
    assert tempo_map.bpm_at(0.0) == 120.0
    assert tempo_map.bpm_at(7.99) == 120.0
    assert tempo_map.bpm_at(8.0) == 90.0

    with pytest.raises(ValueError, match="must start at beat 0"):
        TempoMap.from_marks([TempoMark(4.0, 100.0)])
    with pytest.raises(ValueError, match="at least one tempo mark"):
        TempoMap.from_marks([])
    with pytest.raises(ValueError, match="bpm must be > 0"):
        TempoMap.from_marks([TempoMark(0.0, 0.0)])


def test_duplicate_tempo_events_keep_the_later_one_and_warn() -> None:
    tempo_map = TempoMap.from_marks([TempoMark(0.0, 120.0), TempoMark(0.0, 100.0)])
    assert len(tempo_map.marks) == 1
    assert tempo_map.marks[0].bpm == 100.0
    assert "duplicate tempo event" in tempo_map.warnings[0]


def test_time_conversions_match_the_score_model() -> None:
    parsed = parse_musicxml(FIXTURES / "tempo_changes.musicxml")
    assert parsed.song_score is not None
    score = parsed.song_score
    tempo_map = TempoMap.from_marks(score.tempo_map)

    for beat in (0.0, 1.0, 3.5, 4.0, 7.0, 8.0):
        assert tempo_map.beat_to_seconds(beat) == pytest.approx(
            score.beat_to_seconds(beat), abs=1e-9
        )
        assert tempo_map.seconds_to_beat(score.beat_to_seconds(beat)) == pytest.approx(beat)

    assert tempo_map.beat_to_seconds(4.0) == pytest.approx(2.0)
    assert tempo_map.beat_to_seconds(8.0) == pytest.approx(6.0)
    assert tempo_map.bpm_at(3.9) == 120.0
    assert tempo_map.bpm_at(4.0) == 60.0


def test_tick_conversions_and_segments() -> None:
    tempo_map = TempoMap.from_marks([TempoMark(0.0, 120.0), TempoMark(4.0, 60.0)])
    assert beat_to_tick(1.0, 480) == 480
    assert beat_to_tick(1.333, 480) == 640
    assert tick_to_beat(960, 480) == 2.0
    with pytest.raises(ValueError, match="ppq must be > 0"):
        beat_to_tick(1.0, 0)

    segments = tempo_map.segments(total_beats=8.0)
    assert [(seg.start_beat, seg.end_beat, seg.bpm) for seg in segments] == [
        (0.0, 4.0, 120.0),
        (4.0, 8.0, 60.0),
    ]


def test_tempo_to_microseconds() -> None:
    assert tempo_to_microseconds(120.0) == 500_000
    assert tempo_to_microseconds(80.0) == 750_000
    assert tempo_to_microseconds(60.0) == 1_000_000
    with pytest.raises(ValueError, match="bpm must be > 0"):
        tempo_to_microseconds(0)


def test_midi_tempo_map_round_trip_after_intro_insertion(work_dir: Path) -> None:
    parsed = parse_musicxml(FIXTURES / "tempo_changes.musicxml")
    assert parsed.song_score is not None
    score = build_score_from_musicxml(parsed.song_score, pattern="block", intro_bars=4, outro_bars=4)
    path = write_midi(score, work_dir / "tempo.mid")

    midi = mido.MidiFile(path)
    tempos = [msg for msg in midi.tracks[0] if msg.type == "set_tempo"]
    absolute: list[tuple[int, int]] = []
    tick = 0
    for msg in midi.tracks[0]:
        tick += msg.time
        if msg.type == "set_tempo":
            absolute.append((tick, msg.tempo))

    assert [tempo for _, tempo in absolute] == [500_000, 1_000_000]
    # The source tempo change lives at beat 4; the 4-bar intro shifts it to beat 20.
    assert [tick for tick, _ in absolute] == [0, 20 * 480]
    assert len(tempos) == 2

    # Re-reading through pretty_midi recovers the same map (10 s at 120 BPM).
    from backend.music.midi_generator import inspect_midi

    info = inspect_midi(path)
    assert info["tempo_bpm"] == pytest.approx(120.0)
    assert [change["bpm"] for change in info["tempo_changes"]] == pytest.approx([120.0, 60.0])
    assert info["tempo_changes"][1]["time"] == pytest.approx(10.0, abs=0.01)
