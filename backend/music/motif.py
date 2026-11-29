"""Small, deterministic motif material taken from the source melody.

A motif is a short opening or closing phrase of the source score.  It is used
for the intro/outro of the textured arrangement so those sections quote the
song instead of falling back to an unrelated stock cadence.
"""

from __future__ import annotations

from dataclasses import replace

from backend.models.song_score import MusicNote, SongScore


def _nearest_pitch_class(pitch: int, pitch_class: int) -> int:
    target = (pitch // 12) * 12 + pitch_class
    candidates = [target - 12, target, target + 12]
    return min(candidates, key=lambda value: (abs(value - pitch), value))


def motif_notes(
    score: SongScore,
    *,
    bars: int = 2,
    start_beat: float,
    max_end: float,
    from_end: bool = False,
    resolve_tonic: int | None = None,
) -> tuple[MusicNote, ...]:
    """Copy a short opening/closing melody phrase into ``[start_beat, max_end]``.

    ``from_end`` takes the closing source bars; the phrase is aligned to end at
    ``max_end``.  The last note can be resolved to the tonic for an outro.
    Durations are clipped at the destination boundary so no note leaks into the
    body.
    """
    measures = list(score.measures)
    if not measures or bars <= 0:
        return ()
    count = min(int(bars), len(measures))
    selected = measures[-count:] if from_end else measures[:count]
    window_start = selected[0].start_beat
    window_end = selected[-1].end_beat
    window_duration = window_end - window_start
    if window_duration <= 0:
        return ()
    destination_start = max(0.0, max_end - window_duration) if from_end else start_beat
    source_notes = [
        note
        for note in score.notes
        if window_start - 1e-9 <= note.start_beat < window_end - 1e-9
    ]
    result: list[MusicNote] = []
    for note in source_notes:
        relative = note.start_beat - window_start
        target = destination_start + relative
        if target >= max_end - 1e-9:
            continue
        duration = min(note.duration, window_end - note.start_beat, max_end - target)
        if duration <= 1e-9:
            continue
        result.append(
            replace(note, start_beat=target, duration=duration, velocity=min(100, note.velocity))
        )
    if resolve_tonic is not None and result:
        last = result[-1]
        result[-1] = replace(
            last, pitch=_nearest_pitch_class(last.pitch, resolve_tonic % 12)
        )
    return tuple(sorted(result, key=lambda note: (note.start_beat, note.pitch)))
