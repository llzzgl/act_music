"""Read-back checks for the generated MIDI file.

The file is parsed with ``mido`` (the same public library used by the writer),
never with private ``pretty_midi`` state.  The checks prove that the bytes on
disk still describe the score: note pairs are balanced, every tempo / time /
key event survived, and each track owns exactly one channel.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mido

from backend.evaluation.evaluation_report import CheckResult, CheckStatus
from backend.models.song_score import SongScore
from backend.music.midi_timeline import key_name


@dataclass
class _NotePair:
    start_tick: int
    end_tick: int
    channel: int
    pitch: int
    velocity: int

    @property
    def duration_ticks(self) -> int:
        return self.end_tick - self.start_tick


def _iter_events(track: mido.MidiTrack):
    tick = 0
    for message in track:
        tick += message.time
        yield tick, message


def _fail(name: str, message: str, **metrics: Any) -> CheckResult:
    return CheckResult(name=name, status=CheckStatus.FAIL, message=message, metrics=metrics)


def _pass(name: str, message: str, **metrics: Any) -> CheckResult:
    return CheckResult(name=name, status=CheckStatus.PASS, message=message, metrics=metrics)


def _collect_pairs(midi: mido.MidiFile) -> tuple[list[_NotePair], int, int, int]:
    """Return (pairs, unmatched_on, unmatched_off, overlapping_on)."""
    pairs: list[_NotePair] = []
    unmatched_on = 0
    unmatched_off = 0
    overlapping_on = 0
    for _track_index, track in enumerate(midi.tracks):
        open_notes: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for tick, message in _iter_events(track):
            if message.type not in ("note_on", "note_off"):
                continue
            channel = int(getattr(message, "channel", 0))
            pitch = int(message.note)
            key = (channel, pitch)
            is_on = message.type == "note_on" and message.velocity > 0
            if is_on:
                stack = open_notes.setdefault(key, [])
                if stack:
                    overlapping_on += 1
                stack.append((tick, int(message.velocity)))
            else:
                stack = open_notes.get(key)
                if not stack:
                    unmatched_off += 1
                    continue
                start_tick, velocity = stack.pop()
                pairs.append(
                    _NotePair(
                        start_tick=start_tick,
                        end_tick=tick,
                        channel=channel,
                        pitch=pitch,
                        velocity=velocity,
                    )
                )
        unmatched_on += sum(len(stack) for stack in open_notes.values())
    return pairs, unmatched_on, unmatched_off, overlapping_on


def _expected_tempos(score: SongScore, ppq: int) -> list[tuple[int, int]]:
    from backend.music.tempo_map import beat_to_tick, tempo_to_microseconds

    return [
        (beat_to_tick(mark.beat, ppq), tempo_to_microseconds(mark.bpm))
        for mark in score.tempo_map
    ]


def validate_midi(path: str | Path | None, score: SongScore) -> list[CheckResult]:
    """Read the MIDI file back and compare it with ``score``."""
    if path is None:
        return [
            CheckResult(
                name="midi_file",
                status=CheckStatus.SKIP,
                message="no MIDI path was supplied",
            )
        ]
    midi_path = Path(path)
    try:
        midi = mido.MidiFile(str(midi_path))
    except Exception as exc:  # noqa: BLE001 - corrupt files are a report item
        return [_fail("file_readable", f"cannot read {midi_path.name}: {type(exc).__name__}: {exc}")]

    checks: list[CheckResult] = [
        _pass(
            "file_readable",
            f"{midi_path.name}: MIDI type {midi.type}, {len(midi.tracks)} tracks, "
            f"{midi.ticks_per_beat} PPQ",
            type=midi.type,
            tracks=len(midi.tracks),
            ppq=midi.ticks_per_beat,
        )
    ]
    ppq = midi.ticks_per_beat

    pairs, unmatched_on, unmatched_off, overlapping_on = _collect_pairs(midi)
    if unmatched_on or unmatched_off or overlapping_on:
        checks.append(
            _fail(
                "note_pairing",
                f"{unmatched_on} note-on(s) without note-off, {unmatched_off} orphan "
                f"note-off(s), {overlapping_on} overlapping retrigger(s)",
                unmatched_on=unmatched_on,
                unmatched_off=unmatched_off,
                overlapping_on=overlapping_on,
            )
        )
    else:
        checks.append(_pass("note_pairing", f"{len(pairs)} note-on/off pairs are balanced"))

    expected_notes = sum(len(track.notes) for track in score.tracks)
    if len(pairs) != expected_notes:
        checks.append(
            _fail(
                "note_count",
                f"MIDI contains {len(pairs)} notes but the score tracks hold {expected_notes}",
                midi_notes=len(pairs),
                score_notes=expected_notes,
            )
        )
    else:
        checks.append(_pass("note_count", f"{len(pairs)} notes round-tripped"))

    expected_tempos = _expected_tempos(score, ppq)
    actual_tempos = sorted(
        (tick, int(message.tempo))
        for _, track in [(0, midi.tracks[0])]
        for tick, message in _iter_events(track)
        if message.type == "set_tempo"
    )
    if actual_tempos != expected_tempos:
        checks.append(
            _fail(
                "tempo_events",
                f"tempo events differ: MIDI {actual_tempos} vs score {expected_tempos}",
                midi=actual_tempos,
                score=expected_tempos,
            )
        )
    else:
        checks.append(
            _pass(
                "tempo_events",
                f"{len(expected_tempos)} tempo event(s) match the score tick-for-tick",
                tempos=expected_tempos,
            )
        )

    expected_signatures = [
        (
            round(event.beat * ppq),
            int(event.time_signature.numerator),
            int(event.time_signature.denominator),
        )
        for event in score.time_signature_events
    ] or [(0, int(score.time_signature.numerator), int(score.time_signature.denominator))]
    actual_signatures = [
        (tick, int(message.numerator), int(message.denominator))
        for tick, message in _iter_events(midi.tracks[0])
        if message.type == "time_signature"
    ]
    if sorted(actual_signatures) != sorted(expected_signatures):
        checks.append(
            _fail(
                "time_signature",
                f"time signature events differ: MIDI {actual_signatures} vs "
                f"score {expected_signatures}",
            )
        )
    else:
        checks.append(_pass("time_signature", "time signature events match the score"))

    expected_keys = [
        (round(event.beat * ppq), key_name(event.tonic, event.mode))
        for event in score.key_signature_events
    ]
    actual_keys = [
        (tick, str(message.key))
        for tick, message in _iter_events(midi.tracks[0])
        if message.type == "key_signature"
    ]
    if expected_keys:
        if actual_keys != expected_keys:
            checks.append(
                _fail(
                    "key_signature",
                    f"key signature events differ: MIDI {actual_keys} vs score {expected_keys}",
                )
            )
        else:
            checks.append(_pass("key_signature", "key signature events match the score"))
    else:
        checks.append(
            CheckResult(
                name="key_signature",
                status=CheckStatus.SKIP,
                message="the score has no key-signature events",
            )
        )

    if midi.type != 1:
        checks.append(_fail("file_type", f"expected a type-1 file, got type {midi.type}"))
    elif len(midi.tracks) != len(score.tracks) + 1:
        checks.append(
            _fail(
                "track_count",
                f"expected {len(score.tracks) + 1} MIDI tracks (conductor + parts), "
                f"got {len(midi.tracks)}",
            )
        )
    else:
        channels = sorted({pair.channel for pair in pairs})
        expected_channels = list(range(len(score.tracks)))
        if channels != expected_channels:
            checks.append(
                _fail("channel_layout", f"channels are {channels}, expected {expected_channels}")
            )
        else:
            checks.append(_pass("track_layout", f"{len(score.tracks)} note tracks on separate channels"))

    program_issues: list[str] = []
    for index, score_track in enumerate(score.tracks):
        track = midi.tracks[index + 1]
        programs = [
            int(message.program)
            for _, message in _iter_events(track)
            if message.type == "program_change"
        ]
        if programs != [int(score_track.program)]:
            program_issues.append(f"track {index} programs {programs}, expected {score_track.program}")
    if program_issues:
        checks.append(_fail("program_change", "; ".join(program_issues)))
    else:
        checks.append(_pass("program_change", "every track selects the expected program"))

    if pairs:
        shortest = min(pair.duration_ticks for pair in pairs)
        velocities = {pair.velocity for pair in pairs}
        if shortest <= 0:
            checks.append(_fail("note_duration", f"shortest note lasts {shortest} ticks"))
        elif any(not 1 <= velocity <= 127 for velocity in velocities):
            checks.append(_fail("note_velocity", "a note velocity is outside 1..127"))
        else:
            checks.append(
                _pass(
                    "note_duration",
                    f"shortest note {shortest} ticks, velocities {min(velocities)}..{max(velocities)}",
                    shortest_ticks=shortest,
                )
            )
    else:
        checks.append(_fail("note_duration", "the MIDI file contains no notes"))

    length_tolerance = 0.05
    if midi.length + length_tolerance < score.duration_seconds:
        checks.append(
            _fail(
                "file_length",
                f"MIDI lasts {midi.length:.3f}s but the score needs {score.duration_seconds:.3f}s",
                midi_seconds=round(midi.length, 3),
                score_seconds=round(score.duration_seconds, 3),
            )
        )
    else:
        checks.append(
            _pass(
                "file_length",
                f"MIDI lasts {midi.length:.3f}s for a {score.duration_seconds:.3f}s score",
                midi_seconds=round(midi.length, 3),
            )
        )
    return checks


def note_counts_by_channel(pairs: list[_NotePair]) -> Counter[int]:
    """Small helper used by tests and reports."""
    return Counter(pair.channel for pair in pairs)


__all__ = ["note_counts_by_channel", "validate_midi"]
