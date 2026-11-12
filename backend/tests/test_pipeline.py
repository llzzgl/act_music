"""Whole-song pipeline: sections, bar math, velocities and configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.song_score import VOICE_LEFT, VOICE_RIGHT, TimeSignature
from backend.music.pipeline import PocConfig, build_score, generate, summarize


def expected_note_counts(pattern: str) -> tuple[int, int]:
    return {
        "block": (93, 17),
        "arpeggio": (123, 17),
        "bass_chord": (93, 32),
    }[pattern]


@pytest.mark.parametrize("pattern", ["block", "arpeggio", "bass_chord"])
def test_sixteen_bar_song_structure(pattern: str) -> None:
    score = build_score(PocConfig(pattern=pattern))

    assert score.total_bars == 16
    assert score.total_beats == 64.0
    assert score.duration_seconds == pytest.approx(48.0)
    assert score.time_signature.bar_beats == 4.0
    assert [(s.name, s.start_bar, s.end_bar) for s in score.sections] == [
        ("intro", 1, 4),
        ("body", 5, 12),
        ("outro", 13, 16),
    ]
    assert len(score.chords) == 16
    assert [m.measure_number for m in score.measures] == list(range(1, 17))
    assert score.validate() is None

    right, left = expected_note_counts(pattern)
    counts = {track.name: len(track.notes) for track in score.tracks}
    assert counts == {"right_hand": right, "left_hand": left}


@pytest.mark.parametrize("pattern", ["block", "arpeggio", "bass_chord"])
def test_body_uses_the_requested_progression(pattern: str) -> None:
    score = build_score(PocConfig(pattern=pattern))
    body = [chord.symbol for chord in score.chords if 16 <= chord.start_beat < 48]
    assert body == ["C", "G", "Am", "F", "C", "G", "Am", "F"]


def test_intro_and_outro_are_key_derived() -> None:
    score = build_score(PocConfig(key="G", progression=("G", "C", "Am", "D")))
    assert [chord.symbol for chord in score.chords[:4]] == ["C", "D", "G", "D"]
    assert [chord.symbol for chord in score.chords[-4:]] == ["C", "D", "G", "G"]


def test_section_velocity_scaling() -> None:
    score = build_score(PocConfig(pattern="block", velocity=80))
    right = [note for note in score.tracks[0].notes]
    assert max(note.velocity for note in right if note.start_beat < 16) == 56  # intro 0.7
    assert max(note.velocity for note in right if 16 <= note.start_beat < 48) == 80
    assert max(note.velocity for note in right if note.start_beat >= 48) == 68  # outro 0.85


def test_outro_ends_with_a_sustained_tonic() -> None:
    score = build_score(PocConfig(pattern="arpeggio"))
    last_beat = 60.0
    final_right = [n for n in score.tracks[0].notes if n.start_beat >= last_beat]
    final_left = [n for n in score.tracks[1].notes if n.start_beat >= last_beat]

    assert [n.pitch for n in final_right] == [60, 64, 67]
    assert all(n.duration == pytest.approx(4.0) for n in final_right)
    assert [n.pitch for n in final_left] == [36, 48]


def test_tracks_are_split_by_hand() -> None:
    score = build_score(PocConfig(pattern="bass_chord"))
    assert {track.hand.value for track in score.tracks} == {"right", "left"}
    assert all(n.voice == VOICE_RIGHT for n in score.tracks[0].notes)
    assert all(n.voice == VOICE_LEFT for n in score.tracks[1].notes)
    assert all(n.start_beat >= 0 for n in score.notes)


def test_patterns_are_actually_different() -> None:
    signatures = set()
    for pattern in ("block", "arpeggio", "bass_chord"):
        score = build_score(PocConfig(pattern=pattern))
        signatures.add(tuple(len(track.notes) for track in score.tracks))
    assert len(signatures) == 3


def test_three_four_time_is_supported_end_to_end() -> None:
    score = build_score(
        PocConfig(
            pattern="arpeggio",
            time_signature=TimeSignature(3, 4),
            body_bars=4,
            intro_bars=0,
            outro_bars=0,
        )
    )
    assert score.bar_beats == 3.0
    assert score.total_bars == 4
    assert score.total_beats == 12.0
    assert all(note.end_beat <= 12.0 + 1e-9 for note in score.notes)
    assert [s.name for s in score.sections] == ["body"]


def test_no_intro_and_no_outro() -> None:
    score = build_score(PocConfig(pattern="block", body_bars=4, intro_bars=0, outro_bars=0))
    assert score.total_bars == 4
    assert [(s.name, s.start_bar, s.end_bar) for s in score.sections] == [("body", 1, 4)]
    # The body must still finish with the sustained tonic.
    final = [n for n in score.tracks[0].notes if n.start_beat >= 12.0]
    assert all(n.duration == pytest.approx(4.0) for n in final)


def test_generate_without_render_returns_paths(work_dir: Path) -> None:
    result = generate(
        PocConfig(pattern="block"),
        render=False,
        midi_dir=work_dir,
        wav_dir=work_dir,
    )
    assert Path(result.midi_path).is_file()
    assert result.wav_path is None
    assert result.score.song_id == "poc-block-C-80bpm"


def test_summarize_is_json_friendly() -> None:
    import json

    summary = summarize(build_score(PocConfig(pattern="arpeggio")))
    assert json.loads(json.dumps(summary))["total_bars"] == 16
    assert summary["notes_per_track"] == {"right_hand": 123, "left_hand": 17}


def test_invalid_configuration_is_rejected() -> None:
    with pytest.raises(ValueError):
        PocConfig(pattern="waltz")
    with pytest.raises(ValueError):
        PocConfig(tempo=0)
    with pytest.raises(ValueError):
        PocConfig(intro_bars=0, body_bars=0, outro_bars=0)
