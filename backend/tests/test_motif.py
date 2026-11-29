from __future__ import annotations

from backend.models.arrangement_plan import ArrangementPlan, PhrasePlan
from backend.models.song_score import MusicNote
from backend.music.motif import (
    develop_motif,
    motif_notes,
    select_interlude_phrase,
    sequence_interval,
)
from backend.tests.test_musicxml_integration import parsed


def _phrase(index: int, start_bar: int, tension: float) -> PhrasePlan:
    return PhrasePlan(
        index=index,
        section="body",
        start_bar=start_bar,
        end_bar=start_bar + 3,
        start_beat=(start_bar - 1) * 4.0,
        end_beat=(start_bar + 3) * 4.0,
        chords=(),
        cadence="IAC" if index < 3 else "PAC",
        cadence_bar=start_bar + 3,
        tension=tension,
        melody_peak=72,
        melody_peak_name="C5",
        melody_final="C4",
        melody_density=1.2,
        suggested_hd=1.5,
        suggested_vd=3,
        suggested_texture="ballad_arpeggio",
    )


def test_select_interlude_phrase_prefers_tension_but_skips_the_final_phrase() -> None:
    plan = ArrangementPlan(
        song_id="s",
        title="t",
        key="C major",
        mode="major",
        tempo=100,
        time_signature="4/4",
        bar_beats=4,
        total_bars=12,
        phrase_bars=4,
        phrases=(_phrase(1, 1, 0.3), _phrase(2, 5, 0.8), _phrase(3, 9, 0.95)),
    )
    start_bar, bars, reason, phrase_index, tension = select_interlude_phrase(
        plan, interlude_bars=2
    )
    assert start_bar == 5
    assert bars == 2
    assert phrase_index == 2
    assert tension == 0.8
    assert "张力 0.80" in reason


def test_motif_notes_can_start_from_a_selected_source_bar() -> None:
    source = parsed("c_major_basic.musicxml")
    notes = motif_notes(
        source,
        bars=1,
        start_beat=10.0,
        max_end=14.0,
        source_start_bar=2,
    )
    assert notes
    assert all(10.0 <= note.start_beat < 14.0 for note in notes)
    assert {note.pitch for note in notes} == {
        note.pitch for note in source.notes if note.start_beat >= 4.0
    }


def test_develop_motif_repeats_as_a_sequence_and_clips_to_room() -> None:
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=1.0),
        MusicNote(pitch=64, start_beat=2.0, duration=2.0),
    )
    developed = develop_motif(notes, max_end=12.0, sequence_semitones=3)
    assert len(developed) == 6
    assert [note.start_beat for note in developed] == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
    assert [note.pitch for note in developed] == [60, 64, 63, 67, 66, 70]
    # The last copy is clipped at the destination boundary.
    clipped = develop_motif(notes, max_end=6.0, sequence_semitones=3)
    assert max(note.end_beat for note in clipped) <= 6.0
    # No room for a second statement: preserve the quote unchanged.
    assert develop_motif(notes, max_end=4.0) == notes


def test_sequence_interval_uses_a_diatonic_third() -> None:
    assert sequence_interval("C major") == 4
    assert sequence_interval("A minor") == 3
    assert sequence_interval("not a key") == 3
