"""Manual chord correction and arrangement-version helpers (stage 3).

The analysis result is immutable, so edits return a new
:class:`~backend.models.chord_event.ChordAnalysis`.  A manual edit is locked by
default: a later automatic analysis must not overwrite it.  ``restore_auto``
puts the automatic event back and unlocks the window.

A rendered MIDI/WAV is tied to the chord state through ``chord_digest``.  After
any edit the old :class:`~backend.models.chord_event.ArrangementVersion` is
reported as stale, so callers cannot keep presenting an outdated render as the
latest result.
"""

from __future__ import annotations

from dataclasses import replace

from backend.models.chord_event import (
    ArrangementVersion,
    ChordAnalysis,
    ChordEvent,
    ChordSource,
)
from backend.music.theory import chord_bass_pc, chord_symbol, parse_chord_symbol


def _event_at(analysis: ChordAnalysis, index: int) -> ChordEvent:
    if not 0 <= index < len(analysis.events):
        raise IndexError(
            f"chord index {index} is outside 0..{len(analysis.events) - 1}"
        )
    return analysis.events[index]


def _replace_event(analysis: ChordAnalysis, index: int, event: ChordEvent) -> ChordAnalysis:
    events = list(analysis.events)
    events[index] = event
    return replace(analysis, events=tuple(events))


def manual_edit(
    analysis: ChordAnalysis,
    index: int,
    *,
    root_pc: int | None = None,
    quality: str | None = None,
    inversion: int = 0,
    is_locked: bool = True,
) -> ChordAnalysis:
    """Replace one chord with a user choice, recomputing bass and symbol.

    ``root_pc``/``quality`` default to the current values, so changing only the
    inversion is a one-argument operation.
    """
    event = _event_at(analysis, index)
    root = event.root_pc if root_pc is None else root_pc
    quality_name = event.quality if quality is None else quality
    bass = chord_bass_pc(root, quality_name, inversion)
    updated = replace(
        event,
        root_pc=root,
        quality=quality_name,
        inversion=inversion,
        bass_pc=bass,
        symbol=chord_symbol(root, quality_name, inversion),
        source=ChordSource.MANUAL,
        is_locked=is_locked,
    )
    return _replace_event(analysis, index, updated)


def manual_symbol(analysis: ChordAnalysis, index: int, symbol: str) -> ChordAnalysis:
    """Replace one window from a user-entered chord symbol (slash chords allowed)."""
    spec, bass_pc, inversion = parse_chord_symbol(symbol)
    event = _event_at(analysis, index)
    updated = replace(
        event,
        root_pc=spec.root_pc,
        quality=spec.quality,
        inversion=inversion,
        bass_pc=bass_pc,
        symbol=spec.symbol,
        source=ChordSource.MANUAL,
        is_locked=True,
    )
    return _replace_event(analysis, index, updated)


def set_inversion(analysis: ChordAnalysis, index: int, inversion: int) -> ChordAnalysis:
    """Change only the inversion of an existing (possibly manual) chord."""
    return manual_edit(
        analysis,
        index,
        inversion=inversion,
        is_locked=analysis.events[index].is_locked,
    )


def lock_event(analysis: ChordAnalysis, index: int) -> ChordAnalysis:
    """Prevent a later analysis pass from replacing this window."""
    return _replace_event(analysis, index, replace(_event_at(analysis, index), is_locked=True))


def unlock_event(analysis: ChordAnalysis, index: int) -> ChordAnalysis:
    """Allow a later analysis pass to decide this window again."""
    return _replace_event(analysis, index, replace(_event_at(analysis, index), is_locked=False))


def restore_auto(analysis: ChordAnalysis, automatic: ChordAnalysis, index: int) -> ChordAnalysis:
    """Put the automatic event back for one window and unlock it."""
    event = _event_at(automatic, index)
    restored = replace(event, source=ChordSource.INFERRED, is_locked=False)
    return _replace_event(analysis, index, restored)


def merge_preserving_locks(
    automatic: ChordAnalysis,
    previous: ChordAnalysis | None,
) -> ChordAnalysis:
    """Apply a fresh analysis but keep windows the user locked earlier."""
    if previous is None:
        return automatic
    if len(automatic.events) != len(previous.events):
        raise ValueError(
            "cannot merge analyses with different window counts "
            f"({len(automatic.events)} vs {len(previous.events)})"
        )
    merged: list[ChordEvent] = []
    for fresh, old in zip(automatic.events, previous.events, strict=True):
        merged.append(old if old.is_locked else fresh)
    return replace(
        automatic,
        key_signature=previous.key_signature or automatic.key_signature,
        tonal_center=previous.tonal_center or automatic.tonal_center,
        events=tuple(merged),
    )


def new_arrangement_version(
    analysis: ChordAnalysis,
    *,
    version: int,
    midi_path: str,
    wav_path: str | None = None,
    created_at: str = "",
) -> ArrangementVersion:
    """Record the chord digest together with a rendered arrangement."""
    return ArrangementVersion(
        version=version,
        chords_digest=analysis.digest,
        midi_path=str(midi_path),
        wav_path=None if wav_path is None else str(wav_path),
        created_at=created_at,
    )


def stale_versions(
    versions: list[ArrangementVersion],
    analysis: ChordAnalysis,
) -> list[ArrangementVersion]:
    """Versions whose chord state no longer matches ``analysis``."""
    return [version for version in versions if version.is_stale(analysis.digest)]
