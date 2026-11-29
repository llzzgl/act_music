"""Small, deterministic motif material taken from the source melody.

A motif is a short opening or closing phrase of the source score.  It is used
for the intro/outro of the textured arrangement so those sections quote the
song instead of falling back to an unrelated stock cadence.
"""

from __future__ import annotations

from dataclasses import replace

from backend.models.arrangement_plan import ArrangementPlan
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
    source_start_bar: int | None = None,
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
    if source_start_bar is not None:
        start_index = max(0, min(len(measures) - count, int(source_start_bar) - 1))
        selected = measures[start_index : start_index + count]
    else:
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


def select_interlude_phrase(
    plan: ArrangementPlan,
    *,
    interlude_bars: int,
) -> tuple[int, int, str, int | None, float]:
    """Pick the most striking non-final phrase for an instrumental interlude.

    Returns ``(start_bar, bars, reason, phrase_index, tension)``.  The last
    phrase is excluded because it belongs to the outro; if there is no other
    phrase, the caller falls back to the closing source bars.
    """
    if interlude_bars <= 0 or not plan.phrases:
        return 0, 0, "no interlude", None, 0.0
    candidates = [phrase for phrase in plan.phrases if phrase.index < len(plan.phrases)]
    if not candidates:
        candidates = list(plan.phrases)
    # Prefer tension, then melodic density, then the earliest phrase.  This
    # keeps the interlude recognisably from the song while avoiding a random bar.
    best = max(
        candidates,
        key=lambda phrase: (phrase.tension, phrase.melody_density, -phrase.index),
    )
    bars = max(1, min(int(interlude_bars), best.bar_count, 2))
    reason = (
        f"引用第 {best.start_bar} 小节乐句（张力 {best.tension:.2f}，"
        f"{best.cadence}）"
    )
    return best.start_bar, bars, reason, best.index, best.tension
