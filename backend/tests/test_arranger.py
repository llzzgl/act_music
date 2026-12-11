"""Accompaniment patterns: note placement, ranges and voicing rules."""

from __future__ import annotations

import pytest

from backend.models.song_score import (
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
    Chord,
    MusicNote,
)
from backend.music.piano_arranger import (
    PATTERNS,
    arrange_chord,
    arrange_final_chord,
    arrange_progression,
)
from backend.tests.conftest import assert_no_overlap

C_MAJOR = Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=4.0)


def config(pattern: str, **overrides: object) -> ArrangementConfig:
    return ArrangementConfig(pattern=pattern, **overrides)  # type: ignore[arg-type]


def by_voice(notes: list[MusicNote], voice: int) -> list[MusicNote]:
    return sorted((n for n in notes if n.voice == voice), key=lambda n: (n.start_beat, n.pitch))


def test_all_three_patterns_exist() -> None:
    assert PATTERNS == ("block", "arpeggio", "bass_chord")
    assert {config(p).pattern for p in PATTERNS} == set(PATTERNS)


def test_block_pattern_shape() -> None:
    notes = arrange_chord(C_MAJOR, config("block"))
    right = by_voice(notes, VOICE_RIGHT)
    left = by_voice(notes, VOICE_LEFT)

    assert {note.start_beat for note in right} == {0.0, 2.0}
    assert {note.pitch for note in right} == {60, 64, 67}
    assert all(note.duration == pytest.approx(1.8) for note in right)
    assert [(note.pitch, note.start_beat, note.duration) for note in left] == [(48, 0.0, 4.0)]
    assert_no_overlap(notes)


def test_arpeggio_pattern_shape() -> None:
    notes = arrange_chord(C_MAJOR, config("arpeggio"))
    right = by_voice(notes, VOICE_RIGHT)
    left = by_voice(notes, VOICE_LEFT)

    assert len(right) == 8
    assert [note.start_beat for note in right] == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]
    assert [note.pitch for note in right] == [60, 64, 67, 72, 60, 64, 67, 72]
    assert all(note.duration == pytest.approx(0.45) for note in right)
    assert [note.pitch for note in left] == [48]
    assert_no_overlap(notes)


def test_bass_chord_pattern_shape() -> None:
    notes = arrange_chord(C_MAJOR, config("bass_chord"))
    right = by_voice(notes, VOICE_RIGHT)
    left = by_voice(notes, VOICE_LEFT)

    assert [note.start_beat for note in left] == [0.0, 2.0]
    assert {note.pitch for note in left} == {48}
    assert {note.start_beat for note in right} == {1.0, 3.0}
    assert {note.pitch for note in right} == {60, 64, 67}
    assert all(note.duration == pytest.approx(0.9) for note in right)
    assert_no_overlap(notes)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_notes_stay_inside_their_bar(pattern: str) -> None:
    for chord in (
        C_MAJOR,
        Chord(symbol="Am", root_pc=9, quality="min", start_beat=8.0, duration=4.0),
    ):
        notes = arrange_chord(chord, config(pattern))
        assert notes
        for note in notes:
            assert note.start_beat >= chord.start_beat
            assert note.end_beat <= chord.end_beat + 1e-9
            assert 1 <= note.velocity <= 127
            assert note.voice in (VOICE_RIGHT, VOICE_LEFT)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_pattern_is_bar_length_agnostic(pattern: str) -> None:
    """A 3/4 bar must scale the rhythm instead of producing 4/4 overflows."""
    chord = Chord(symbol="F", root_pc=5, quality="maj", start_beat=0.0, duration=3.0)
    notes = arrange_chord(chord, config(pattern))
    assert all(note.end_beat <= 3.0 + 1e-9 for note in notes)
    assert_no_overlap(notes)


def test_velocity_scaling_follows_the_arrangement() -> None:
    loud = arrange_chord(C_MAJOR, config("block", velocity=100))
    soft = arrange_chord(C_MAJOR, config("block", velocity=100), velocity_scale=0.5)

    assert max(note.velocity for note in loud if note.voice == VOICE_RIGHT) == 100
    assert max(note.velocity for note in soft if note.voice == VOICE_RIGHT) == 50
    assert max(note.velocity for note in loud if note.voice == VOICE_LEFT) == 85
    assert max(note.velocity for note in soft if note.voice == VOICE_LEFT) == 42


def test_final_chord_is_sustained_and_anchored() -> None:
    notes = arrange_final_chord(C_MAJOR, config("arpeggio"))
    right = by_voice(notes, VOICE_RIGHT)
    left = by_voice(notes, VOICE_LEFT)

    assert [(n.pitch, n.start_beat, n.duration) for n in right] == [
        (60, 0.0, 4.0),
        (64, 0.0, 4.0),
        (67, 0.0, 4.0),
    ]
    assert [(n.pitch, n.start_beat, n.duration) for n in left] == [
        (36, 0.0, 4.0),
        (48, 0.0, 4.0),
    ]


def test_progression_marks_only_the_last_chord_as_ending() -> None:
    chords = [
        Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=4.0),
        Chord(symbol="G", root_pc=7, quality="maj", start_beat=4.0, duration=4.0),
    ]
    notes = arrange_progression(chords, config("arpeggio"), final_chord=True)
    last_bar = [note for note in notes if note.start_beat >= 4.0 and note.voice == VOICE_RIGHT]

    assert len(last_bar) == 3
    assert all(note.duration == pytest.approx(4.0) for note in last_bar)


def test_unsupported_pattern_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported pattern"):
        ArrangementConfig(pattern="waltz")


def test_unsupported_quality_is_rejected() -> None:
    with pytest.raises(ValueError):
        Chord(symbol="Cmin7b5", root_pc=0, quality="min7b5", start_beat=0.0, duration=4.0)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_high_density_expands_the_pattern(pattern: str) -> None:
    full = arrange_chord(C_MAJOR, config(pattern))
    dense = arrange_chord(C_MAJOR, config(pattern), density=2.5)

    assert len(dense) > len(full)
    assert_no_overlap(dense)


def test_compound_68_arpeggio_splits_full_and_half_bar() -> None:
    full_68 = Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=3.0)
    notes = arrange_chord(full_68, config("arpeggio"), is_compound_68=True)
    right = by_voice(notes, VOICE_RIGHT)

    assert [note.start_beat for note in right] == pytest.approx([0.0, 0.5, 1.0, 1.5, 2.0, 2.5])
    assert [note.pitch for note in right] == [60, 64, 67, 72, 67, 64]
    assert right[0].velocity > right[1].velocity
    assert right[3].velocity > right[4].velocity
    assert_no_overlap(notes)

    half_68 = Chord(symbol="G", root_pc=7, quality="maj", start_beat=1.5, duration=1.5)
    half_notes = arrange_chord(half_68, config("arpeggio"), is_compound_68=True)
    half_right = by_voice(half_notes, VOICE_RIGHT)
    assert [note.start_beat for note in half_right] == pytest.approx([1.5, 2.0, 2.5])
    assert half_right[0].velocity > half_right[1].velocity
    assert_no_overlap(half_notes)


def test_compound_68_bass_chord_and_block() -> None:
    full_68 = Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=3.0)
    bc_notes = arrange_chord(full_68, config("bass_chord"), is_compound_68=True)
    bc_left = by_voice(bc_notes, VOICE_LEFT)
    bc_right = by_voice(bc_notes, VOICE_RIGHT)

    assert [note.start_beat for note in bc_left] == pytest.approx([0.0, 1.5])
    assert sorted({note.start_beat for note in bc_right}) == pytest.approx([0.5, 1.0, 2.0, 2.5])
    assert_no_overlap(bc_notes)

    dense_block = arrange_chord(full_68, config("block"), density=2.5, is_compound_68=True)
    assert sorted({note.start_beat for note in by_voice(dense_block, VOICE_RIGHT)}) == pytest.approx(
        [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
    )
    assert_no_overlap(dense_block)


def test_texture_compound_68_partial_bar_and_right_comp() -> None:
    from backend.music.texture_arranger import _add_accompaniment, _add_right_comp

    half_68 = Chord(symbol="F", root_pc=5, quality="maj", start_beat=1.5, duration=1.5)
    left_notes: list[MusicNote] = []
    _add_accompaniment(
        left_notes,
        half_68,
        style="ballad_arpeggio",
        hd=1.5,
        tension=0.3,
        phrase_index=0,
        note_index=0,
        bar_beats=3.0,
        total_end_beat=12.0,
        is_compound_68=True,
    )
    arpeggio_starts = sorted(n.start_beat for n in left_notes if n.pitch != 41)
    assert arpeggio_starts == pytest.approx([1.5, 2.0, 2.5])

    right_notes: list[MusicNote] = []
    full_68 = Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=3.0)
    _add_right_comp(
        right_notes,
        full_68,
        style="ballad_arpeggio",
        hd=1.5,
        tension=0.3,
        phrase_index=0,
        bar_start=0.0,
        bar_end=3.0,
        bar_beats=3.0,
        note_index=0,
        is_compound_68=True,
    )
    assert [n.start_beat for n in right_notes] == pytest.approx([0.0, 0.5, 1.0, 1.5, 2.0, 2.5])

