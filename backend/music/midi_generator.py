"""MIDI serialization and read-back for :class:`~backend.models.song_score.SongScore`.

Writing is delegated to :mod:`backend.music.midi_timeline` (mido + public
tempo-map arithmetic).  Reading uses pretty_midi, which doubles as an
independent validator of the bytes the writer produced: a file that pretty_midi
cannot parse is not a usable MIDI file.

No private attributes of either library are used here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pretty_midi

from backend.models.song_score import SongScore
from backend.music.midi_timeline import DEFAULT_PPQ, build_midi

DEFAULT_RESOLUTION = DEFAULT_PPQ
DEFAULT_PROGRAM = 0  # General MIDI acoustic grand piano


def write_midi(score: SongScore, path: str | Path) -> Path:
    """Write ``score`` as a type-1 MIDI file and return the resulting path."""
    if not score.tracks:
        raise ValueError("cannot write MIDI: the score has no tracks")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    build_midi(score).save(str(destination))
    return destination


def inspect_midi(path: str | Path) -> dict[str, Any]:
    """Read a MIDI file back and summarize it for tests and CLI reports."""
    midi = pretty_midi.PrettyMIDI(str(path))
    instruments = []
    control_changes: list[dict[str, Any]] = []
    min_pitch: int | None = None
    max_pitch: int | None = None
    note_count = 0
    for instrument in midi.instruments:
        pitches = [note.pitch for note in instrument.notes]
        note_count += len(pitches)
        for control in instrument.control_changes:
            control_changes.append(
                {
                    "track": instrument.name,
                    "controller": int(control.number),
                    "value": int(control.value),
                    "time": round(float(control.time), 4),
                }
            )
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
                "control_change_count": len(instrument.control_changes),
            }
        )

    tempo_times, tempi = midi.get_tempo_changes()
    tempo_changes = [
        {"time": round(float(time), 3), "bpm": round(float(bpm), 3)}
        for time, bpm in zip(tempo_times, tempi, strict=True)
    ]

    return {
        "path": str(Path(path).resolve()),
        "resolution": int(midi.resolution),
        "tempo_bpm": round(float(tempi[0]), 3),
        "tempo_changes": tempo_changes,
        "duration_seconds": round(float(midi.get_end_time()), 3),
        "track_count": len(midi.instruments),
        "note_count": int(note_count),
        "control_changes": control_changes,
        "min_pitch": int(min_pitch) if min_pitch is not None else None,
        "max_pitch": int(max_pitch) if max_pitch is not None else None,
        "instruments": instruments,
    }
