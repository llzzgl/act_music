"""Manual chord correction, locking and arrangement-version staleness."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.chord_event import ChordAnalysis, ChordSource
from backend.music.chord_analysis import analyze_chords
from backend.music.chord_editing import (
    lock_event,
    manual_edit,
    merge_preserving_locks,
    new_arrangement_version,
    restore_auto,
    set_inversion,
    stale_versions,
    unlock_event,
)
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chords" / "major"


@pytest.fixture()
def analysis():
    parsed = parse_musicxml(FIXTURES / "c_major_progression.musicxml")
    assert parsed.song_score is not None
    return analyze_chords(parsed.song_score)


def test_manual_edit_recomputes_symbol_bass_and_digest(analysis) -> None:
    before = analysis.digest

    edited = manual_edit(analysis, 0, root_pc=7, quality="maj")

    event = edited.events[0]
    assert event.symbol == "G"
    assert event.bass_pc == 7
    assert event.inversion == 0
    assert event.source is ChordSource.MANUAL
    assert event.is_locked is True
    assert edited.digest != before
    # The unedited windows keep their automatic decisions.
    assert edited.events[1] == analysis.events[1]


def test_set_inversion_keeps_the_chord_root(analysis) -> None:
    edited = set_inversion(analysis, 0, 2)

    event = edited.events[0]
    assert event.symbol == "C/G"
    assert event.root_pc == 0
    assert event.bass_pc == 7
    assert event.inversion == 2


def test_lock_state_can_be_toggled(analysis) -> None:
    locked = lock_event(analysis, 1)
    assert locked.events[1].is_locked is True

    unlocked = unlock_event(locked, 1)
    assert unlocked.events[1].is_locked is False


def test_restore_auto_returns_to_the_inferred_event(analysis) -> None:
    edited = manual_edit(analysis, 0, root_pc=11, quality="dim")

    restored = restore_auto(edited, analysis, 0)

    assert restored.events[0] == analysis.events[0]
    assert restored.events[0].source is ChordSource.INFERRED
    assert restored.events[0].is_locked is False


def test_merge_preserving_locks_keeps_user_choices(analysis) -> None:
    edited = manual_edit(analysis, 0, root_pc=7, quality="maj")

    merged = merge_preserving_locks(analysis, edited)

    assert merged.events[0] == edited.events[0]
    assert merged.events[1] == analysis.events[1]


def test_merge_rejects_mismatched_window_counts(analysis) -> None:
    shorter = ChordAnalysis(
        analysis.key_signature,
        analysis.tonal_center,
        analysis.events[:2],
    )

    with pytest.raises(ValueError, match="different window counts"):
        merge_preserving_locks(analysis, shorter)


def test_arrangement_version_becomes_stale_after_an_edit(analysis, work_dir: Path) -> None:
    version = new_arrangement_version(
        analysis,
        version=1,
        midi_path=str(work_dir / "take-1.mid"),
        created_at="2026-11-14T00:00:00",
    )
    assert version.is_stale(analysis.digest) is False
    assert stale_versions([version], analysis) == []

    edited = manual_edit(analysis, 2, root_pc=11, quality="dim")

    assert version.is_stale(edited.digest) is True
    assert stale_versions([version], edited) == [version]


def test_out_of_range_edits_are_rejected(analysis) -> None:
    with pytest.raises(IndexError, match="outside"):
        manual_edit(analysis, 99, root_pc=0)
