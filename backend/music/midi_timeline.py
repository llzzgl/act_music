"""Serialize :class:`~backend.models.song_score.SongScore` to a MIDI file with mido.

Design (phase-3 hardening):

* ``tempo_map`` owns every beat -> tick / beat -> second conversion.
* ``mido`` writes file-level events (tempo, time signature, key signature) and
  note events through its public message API.
* ``pretty_midi`` is only used to *read* files back independently (see
  :func:`backend.music.midi_generator.inspect_midi`), so the writer no longer
  depends on ``pretty_midi._tick_scales`` / ``_update_tick_to_time``.

The producer emits a type-1 file: track 0 is the conductor track, one track per
:class:`~backend.models.song_score.Track`, channel = track index.
"""

from __future__ import annotations

from collections.abc import Iterable

import mido
from mido import Message, MetaMessage, MidiFile, MidiTrack

from backend.models.song_score import SongScore, TimeSignatureEvent, Track
from backend.music.tempo_map import TempoMap, beat_to_tick, tempo_to_microseconds

DEFAULT_PPQ = 480

#: Events that share a tick are emitted in this order; note-offs precede
#: note-ons so a repeated pitch never sustains into its next attack.
_TICK_PRIORITY = {
    "set_tempo": 0,
    "time_signature": 1,
    "key_signature": 2,
    "track_name": 3,
    "program_change": 4,
    "note_off": 5,
    "control_change": 6,
    "note_on": 7,
}

_SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")


def key_name(tonic_pc: int, mode: str, fifths: int | None = None) -> str:
    """MIDI key-signature name (``'C'``, ``'F#'``, ``'Bb'``, ``'Am'``, ...)."""
    if mode not in ("major", "minor"):
        raise ValueError(f"mode must be 'major' or 'minor', got {mode!r}")
    from backend.music.theory import key_fifths

    resolved_fifths = key_fifths(int(tonic_pc) % 12, mode) if fifths is None else fifths
    names = _FLAT_NAMES if resolved_fifths < 0 else _SHARP_NAMES
    name = names[int(tonic_pc) % 12]
    return f"{name}m" if mode == "minor" else name


def _flush(track: MidiTrack, events: Iterable[tuple[int, mido.Message]]) -> None:
    """Append absolute-tick events using delta times and close the track."""
    ordered = sorted(events, key=lambda item: (item[0], _TICK_PRIORITY.get(item[1].type, 9)))
    previous_tick = 0
    for tick, message in ordered:
        tick = max(tick, previous_tick)
        track.append(message.copy(time=tick - previous_tick))
        previous_tick = tick
    track.append(MetaMessage("end_of_track", time=0))


def _conductor_track(score: SongScore, tempo_map: TempoMap, ppq: int) -> MidiTrack:
    track = MidiTrack()
    events: list[tuple[int, mido.Message]] = [
        (0, MetaMessage("track_name", name="conductor"))
    ]
    for mark in tempo_map.marks:
        events.append(
            (
                beat_to_tick(mark.beat, ppq),
                MetaMessage("set_tempo", tempo=tempo_to_microseconds(mark.bpm)),
            )
        )

    signatures = list(score.time_signature_events) or [
        TimeSignatureEvent(beat=0.0, time_signature=score.time_signature)
    ]
    for event in signatures:
        signature = event.time_signature
        events.append(
            (
                beat_to_tick(event.beat, ppq),
                MetaMessage(
                    "time_signature",
                    numerator=int(signature.numerator),
                    denominator=int(signature.denominator),
                ),
            )
        )

    for event in score.key_signature_events:
        events.append(
            (
                beat_to_tick(event.beat, ppq),
                MetaMessage("key_signature", key=key_name(event.tonic, event.mode, event.fifths)),
            )
        )
    _flush(track, events)
    return track


def _note_track(score: SongScore, track: Track, channel: int, ppq: int) -> MidiTrack:
    midi_track = MidiTrack()
    events: list[tuple[int, mido.Message]] = [
        (0, MetaMessage("track_name", name=str(track.name))),
        (
            0,
            Message(
                "program_change",
                channel=channel,
                program=int(track.program),
            ),
        ),
    ]
    for event in track.control_changes:
        events.append(
            (
                beat_to_tick(event.beat, ppq),
                Message(
                    "control_change",
                    channel=channel,
                    control=int(event.controller),
                    value=int(event.value),
                ),
            )
        )
    for note in track.notes:
        start = beat_to_tick(note.start_beat, ppq)
        end = max(beat_to_tick(note.end_beat, ppq), start + 1)
        events.append(
            (
                start,
                Message(
                    "note_on",
                    channel=channel,
                    note=int(note.pitch),
                    velocity=int(note.velocity),
                ),
            )
        )
        events.append(
            (
                end,
                Message("note_off", channel=channel, note=int(note.pitch), velocity=0),
            )
        )
    _flush(midi_track, events)
    return midi_track


def build_midi(score: SongScore, *, ppq: int = DEFAULT_PPQ) -> MidiFile:
    """Return an in-memory type-1 MIDI file for ``score``."""
    if ppq <= 0:
        raise ValueError(f"ppq must be > 0, got {ppq}")
    if not score.tracks:
        raise ValueError("cannot write MIDI: the score has no tracks")
    score.validate()

    tempo_map = TempoMap.from_marks(score.tempo_map)
    midi = MidiFile(type=1, ticks_per_beat=ppq)
    midi.tracks.append(_conductor_track(score, tempo_map, ppq))
    for index, track in enumerate(score.tracks):
        if index > 15:
            raise ValueError("MIDI supports at most 16 tracks (one channel each)")
        midi.tracks.append(_note_track(score, track, index, ppq))
    return midi


def write_midi(score: SongScore, path, *, ppq: int = DEFAULT_PPQ):
    """Write ``score`` to ``path`` as a type-1 MIDI file."""
    from pathlib import Path

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    build_midi(score, ppq=ppq).save(str(destination))
    return destination
