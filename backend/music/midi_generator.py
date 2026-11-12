"""MIDI serialization for :class:`~backend.models.song_score.SongScore`.

``pretty_midi`` is the writer required by the project's technology table. Beats
are converted to seconds through the score's tempo map, so a future tempo change
does not require touching this module.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pretty_midi

from backend.models.song_score import SongScore

DEFAULT_RESOLUTION = 480
DEFAULT_PROGRAM = 0  # General MIDI acoustic grand piano


def write_midi(score: SongScore, path: str | Path) -> Path:
    """Write ``score`` as a type-1 MIDI file and return the resulting path."""
    if not score.tracks:
        raise ValueError("cannot write MIDI: the score has no tracks")

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    score.validate()
    midi = pretty_midi.PrettyMIDI(initial_tempo=float(score.tempo), resolution=DEFAULT_RESOLUTION)

    for mark in score.tempo_map[1:]:
        midi.tempo_changes.append(
            pretty_midi.TempoChange(bpm=float(mark.bpm), time=score.beat_to_seconds(mark.beat))
        )

    for track in score.tracks:
        instrument = pretty_midi.Instrument(
            program=int(track.program),
            is_drum=False,
            name=track.name,
        )
        for note in track.notes:
            instrument.notes.append(
                pretty_midi.Note(
                    velocity=int(note.velocity),
                    pitch=int(note.pitch),
                    start=score.beat_to_seconds(note.start_beat),
                    end=score.beat_to_seconds(note.end_beat),
                )
            )
        midi.instruments.append(instrument)

    midi.write(str(destination))
    return destination


def inspect_midi(path: str | Path) -> dict[str, Any]:
    """Read a MIDI file back and summarize it for tests and CLI reports."""
    midi = pretty_midi.PrettyMIDI(str(path))
    instruments = []
    min_pitch: int | None = None
    max_pitch: int | None = None
    note_count = 0
    for instrument in midi.instruments:
        pitches = [note.pitch for note in instrument.notes]
        note_count += len(pitches)
        if pitches:
            min_pitch = min(pitches) if min_pitch is None else min(min_pitch, min(pitches))
            max_pitch = max(pitches) if max_pitch is None else max(max_pitch, max(pitches))
        instruments.append(
            {
                "name": instrument.name,
                "program": int(instrument.program),
                "is_drum": bool(instrument.is_drum),
                "note_count": len(pitches),
                "min_pitch": int(min(pitches)) if pitches else None,
                "max_pitch": int(max(pitches)) if pitches else None,
            }
        )

    return {
        "path": str(Path(path).resolve()),
        "resolution": int(midi.resolution),
        "tempo_bpm": round(float(midi.get_tempo_changes()[1][0]), 3),
        "duration_seconds": round(float(midi.get_end_time()), 3),
        "track_count": len(midi.instruments),
        "note_count": int(note_count),
        "min_pitch": int(min_pitch) if min_pitch is not None else None,
        "max_pitch": int(max_pitch) if max_pitch is not None else None,
        "instruments": instruments,
    }
