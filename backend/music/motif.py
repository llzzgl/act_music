"""Small, deterministic motif material taken from the source melody.

A motif is a short opening or closing phrase of the source score.  It is used
for the intro/outro of the textured arrangement so those sections quote the
song instead of falling back to an unrelated stock cadence.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from backend.models.arrangement_plan import ArrangementPlan
from backend.models.song_score import MusicNote, SongScore
from backend.music.theory import parse_key_name

_EXPLICIT_INTRO_NAMES = {"前奏", "序奏", "prelude", "引子"}
_GENERIC_INTRO_NAMES = {"intro", *_EXPLICIT_INTRO_NAMES}


def _bar_has_singing_lyrics(score: SongScore, bar_number: int) -> bool:
    lyrics = score.metadata.get("lyrics") or ()
    if not isinstance(lyrics, list):
        return False
    for item in lyrics:
        if not isinstance(item, dict):
            continue
        if item.get("bar") != bar_number:
            continue
        text = re.sub(r"[\s，。、！？；：“”‘’（）()【】\[\]\.,!?:\-]+", "", str(item.get("text") or ""))
        if text and text.lower() not in _GENERIC_INTRO_NAMES and "间奏" not in text:
            return True
    return False


def has_explicit_intro(score: SongScore) -> bool:
    """Return True when the source score already contains an explicit intro section."""
    markers = score.metadata.get("structure_markers") or ()
    if isinstance(markers, list):
        for marker in markers:
            if not isinstance(marker, dict):
                continue
            if marker.get("kind") == "section" and marker.get("bar") == 1:
                label = str(marker.get("label") or "").strip().lower()
                if label in _GENERIC_INTRO_NAMES:
                    return True

    segments = score.metadata.get("segments") or ()
    if isinstance(segments, list):
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            if seg.get("start_bar") == 1:
                name = str(seg.get("name") or "").strip().lower()
                if name in _EXPLICIT_INTRO_NAMES:
                    return True
                if name == "intro" and not _bar_has_singing_lyrics(score, 1):
                    return True

    for sec in score.sections:
        if sec.start_bar == 1:
            name = sec.name.strip().lower()
            if name in _EXPLICIT_INTRO_NAMES:
                return True
            if name == "intro" and not _bar_has_singing_lyrics(score, 1):
                return True
    return False


def select_closing_intro_window(
    score: SongScore,
    plan: ArrangementPlan,
    *,
    target_bars: int,
) -> tuple[int, int, float, float] | None:
    """Pick the closing 1–2 phrases of ``score`` that fit into ``target_bars``.

    Returns ``(start_bar, end_bar, source_start_beat, source_end_beat)`` in
    1-based measure coordinates, or ``None`` if no bars are available.
    """
    measures = list(score.measures)
    if target_bars <= 0 or not measures:
        return None
    total = len(measures)
    start_bar = max(1, total - target_bars + 1)
    end_bar = total

    def _has_melody(sb: int, eb: int) -> bool:
        s_beat = float(measures[sb - 1].start_beat)
        e_beat = float(measures[eb - 1].end_beat)
        count = sum(1 for n in score.notes if s_beat - 1e-9 <= n.start_beat < e_beat - 1e-9)
        return count >= 2

    if plan.phrases:
        last_one = plan.phrases[-1]
        one_count = max(1, last_one.end_bar - last_one.start_bar + 1)
        min_phrase_bars = 2 if target_bars >= 2 and total >= 2 else 1
        if len(plan.phrases) >= 2:
            prev_phrase = plan.phrases[-2]
            two_count = max(1, last_one.end_bar - prev_phrase.start_bar + 1)
            if two_count <= target_bars and _has_melody(prev_phrase.start_bar, last_one.end_bar):
                start_bar = max(1, prev_phrase.start_bar)
                end_bar = min(total, last_one.end_bar)
            elif (
                min_phrase_bars <= one_count <= target_bars
                and _has_melody(last_one.start_bar, last_one.end_bar)
            ):
                start_bar = max(1, last_one.start_bar)
                end_bar = min(total, last_one.end_bar)
        elif (
            min_phrase_bars <= one_count <= target_bars
            and _has_melody(last_one.start_bar, last_one.end_bar)
        ):
            start_bar = max(1, last_one.start_bar)
            end_bar = min(total, last_one.end_bar)

    src_start_beat = float(measures[start_bar - 1].start_beat)
    src_end_beat = float(measures[end_bar - 1].end_beat)
    if src_end_beat <= src_start_beat:
        return None
    return start_bar, end_bar, src_start_beat, src_end_beat


def _nearest_pitch_class(pitch: int, pitch_class: int) -> int:
    target = (pitch // 12) * 12 + pitch_class
    candidates = [target - 12, target, target + 12]
    return min(candidates, key=lambda value: (abs(value - pitch), value))


def sequence_interval(key_signature: str) -> int:
    """Return a diatonic third (major key: +4, minor key: +3)."""
    try:
        _, mode = parse_key_name(key_signature)
    except (TypeError, ValueError):
        return 3
    return 4 if mode == "major" else 3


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


def develop_motif(
    notes: Sequence[MusicNote],
    *,
    max_end: float,
    sequence_semitones: int = 3,
) -> tuple[MusicNote, ...]:
    """Repeat a motif as a rising sequence while the destination has room.

    The source material is kept first; subsequent copies start at the end of the
    previous copy and are transposed by ``sequence_semitones``.  Notes that would
    cross ``max_end`` are clipped, and copies that do not fit at all are skipped.
    """
    if not notes:
        return ()
    ordered = sorted(notes, key=lambda note: (note.start_beat, note.pitch))
    first = ordered[0].start_beat
    span = max(note.end_beat for note in ordered) - first
    if span <= 0:
        return tuple(ordered)
    result = list(ordered)
    offset = span
    direction = 1 if sequence_semitones >= 0 else -1
    step = abs(int(sequence_semitones)) or 3
    while first + offset + span <= max_end + 1e-6:
        transposed = step * direction * (offset // span)
        for note in ordered:
            start = note.start_beat + offset
            if start >= max_end - 1e-6:
                continue
            duration = min(note.duration, max_end - start)
            if duration <= 0.05:
                continue
            pitch = note.pitch + int(transposed)
            if not 0 <= pitch <= 127:
                continue
            result.append(
                replace(
                    note,
                    pitch=pitch,
                    start_beat=start,
                    duration=duration,
                    velocity=max(1, min(127, note.velocity - 3)),
                )
            )
        offset += span
    return tuple(sorted(result, key=lambda note: (note.start_beat, note.pitch)))
