"""Phrase-aware melody-and-texture arrangement.

The classic ``block``/``arpeggio``/``bass_chord`` patterns repeat one fixed
figure for every bar.  This module provides the optional ``texture`` pattern:
the recognized melody is kept as a guide line, while the left hand follows the
:class:`~backend.models.arrangement_plan.ArrangementPlan` gathered from the
chords and phrases.  It is deliberately rule based and deterministic so the
result can be inspected bar by bar.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from backend.models.arrangement_plan import ArrangementPlan, PhrasePlan
from backend.models.chord_event import ChordAnalysis
from backend.models.song_score import (
    EPS,
    VOICE_LEFT,
    VOICE_RIGHT,
    Chord,
    ControlChange,
    MusicNote,
    SongScore,
)
from backend.music.emotion import apply_emotion, get_emotion
from backend.music.expression import (
    ExpressionPlan,
    PhraseExpression,
    build_expression_plan,
    dynamic_velocity,
)
from backend.music.motif import (
    develop_motif,
    has_explicit_intro,
    motif_notes,
    select_closing_intro_window,
    select_interlude_phrase,
    sequence_interval,
)
from backend.music.phrase_analysis import analyze_bar_pickup, build_arrangement_plan
from backend.music.theory import CHORD_INTERVALS, midi_pitch, parse_key_name
from backend.music.timeline import BarPosition

TEXTURE_PATTERN = "texture"

#: A small overlap makes different-pitch phrase neighbours touch without
#: merging them into one MIDI note.
LEGATO_OVERLAP = 0.04

#: The left hand stays below this pitch so the melody has room above it.
_TENOR_MAX = 55


@dataclass(frozen=True)
class TextureArrangement:
    """Notes plus the plan that produced them."""

    notes: tuple[MusicNote, ...]
    melody: tuple[MusicNote, ...]
    accompaniment: tuple[MusicNote, ...]
    plan: ArrangementPlan
    legato_notes: int
    right_hand_comp: tuple[MusicNote, ...] = ()
    expression: ExpressionPlan | None = None
    pedal_events: tuple[ControlChange, ...] = ()
    melody_mode: str = "throughout"
    guide_bars: tuple[int, ...] = ()
    emotion: str = "neutral"
    motif_notes: tuple[MusicNote, ...] = ()
    intro_source: dict[str, object] | None = None
    interlude_source: dict[str, object] | None = None


def _clamp(value: float, low: float, high: float) -> int:
    return max(int(low), min(int(high), round(value)))


def _bass_pitch(chord: Chord, bass_pc: int) -> int:
    return midi_pitch(bass_pc, 2)


def _tenor_tones(chord: Chord, bass_pitch: int) -> list[int]:
    """Voice a chord between about G2 and G3, leaving the melody above."""
    tones: list[int] = []
    for interval in CHORD_INTERVALS[chord.quality]:
        pitch_class = (chord.root_pc + interval) % 12
        pitch = midi_pitch(pitch_class, 3)
        while pitch > _TENOR_MAX:
            pitch -= 12
        while pitch < 43:
            pitch += 12
        if pitch <= _TENOR_MAX and pitch != bass_pitch and pitch not in tones:
            tones.append(pitch)
    return sorted(tones)


def _add(
    notes: list[MusicNote],
    pitch: int,
    start: float,
    duration: float,
    velocity: int,
    *,
    voice: int,
) -> None:
    if not 0 <= pitch <= 127 or duration <= 0.05 or start < 0:
        return
    # A repeated bass note must not overlap its previous instance: the shared
    # score validator treats same-pitch retriggers as an invalid overlap.
    for index in range(len(notes) - 1, -1, -1):
        previous = notes[index]
        if previous.voice != voice or previous.pitch != pitch:
            continue
        if previous.start_beat >= start - EPS:
            if previous.start_beat <= start + EPS:
                return
            continue
        if start < previous.end_beat - EPS:
            clipped = start - previous.start_beat
            if clipped <= 0.05:
                return
            notes[index] = replace(previous, duration=clipped)
        break
    notes.append(
        MusicNote(
            pitch=pitch,
            start_beat=start,
            duration=duration,
            velocity=_clamp(velocity, 1, 127),
            voice=voice,
            voice_id=1 if voice == VOICE_RIGHT else 2,
        )
    )


def _apply_legato(notes: list[MusicNote]) -> tuple[list[MusicNote], int]:
    """Connect different-pitch neighbours without re-attacking repeated notes."""
    ordered = sorted(notes, key=lambda note: (note.start_beat, note.pitch))
    result: list[MusicNote] = []
    connected = 0
    for index, note in enumerate(ordered):
        if index + 1 < len(ordered):
            following = ordered[index + 1]
            if (
                abs(note.end_beat - following.start_beat) < EPS
                and note.pitch != following.pitch
            ):
                note = replace(note, duration=note.duration + LEGATO_OVERLAP)
                connected += 1
        result.append(note)
    return result, connected


def _phrase_for_bar(plan: ArrangementPlan, body_bar: int) -> PhrasePlan:
    for phrase in plan.phrases:
        if phrase.start_bar <= body_bar <= phrase.end_bar:
            return phrase
    return plan.phrases[-1]


def _body_velocity(
    style: str,
    hd: float,
    tension: float,
    start_beat: float,
    *,
    bar_beats: float,
    note_index: int,
    dynamic: float = 0.55,
    is_triple_34: bool = False,
) -> int:
    if style.startswith("intro"):
        base = 39.0
    elif style == "outro_sustain":
        base = 42.0
    else:
        base = 45.0 + 10.0 * min(1.0, hd / 2.5) + 5.0 * tension
    base *= 0.82 + 0.3 * max(0.0, min(1.0, dynamic))
    phase = start_beat % bar_beats
    if is_triple_34:
        accent = 5 if abs(phase) < 0.1 else -2
    else:
        accent = 5 if abs(phase) < 0.1 else 2 if abs(phase - bar_beats / 2) < 0.1 else -3
    human = (note_index * 7) % 5 - 2
    return _clamp(base + accent + human, 34, 76)


def _fix_same_pitch_overlaps(notes: Sequence[MusicNote]) -> tuple[MusicNote, ...]:
    """Clip invalid same-voice/pitch overlaps before the score validator sees them."""
    kept: list[MusicNote] = []
    last: dict[tuple[int, int], int] = {}
    for note in sorted(notes, key=lambda item: (item.start_beat, item.pitch, item.voice)):
        key = (note.voice, note.pitch)
        index = last.get(key)
        if index is not None:
            previous = kept[index]
            if note.start_beat < previous.end_beat - EPS:
                clipped = note.start_beat - previous.start_beat
                if clipped <= 0.05:
                    continue
                kept[index] = replace(previous, duration=clipped)
        last[key] = len(kept)
        kept.append(note)
    return tuple(sorted(kept, key=lambda item: (item.start_beat, item.pitch)))


def _avoid_overlap(
    notes: Sequence[MusicNote], existing: Sequence[MusicNote]
) -> list[MusicNote]:
    """Trim motif notes that would collide with a sustained melody/accompaniment."""
    result: list[MusicNote] = []
    for note in notes:
        start = note.start_beat
        for other in existing:
            if other.voice != note.voice or other.pitch != note.pitch:
                continue
            if other.start_beat < start + note.duration - EPS and other.end_beat > start + EPS:
                start = max(start, other.end_beat)
        duration = note.duration - (start - note.start_beat)
        if duration > 0.05:
            result.append(replace(note, start_beat=start, duration=duration))
    return result


def _add_accompaniment(
    notes: list[MusicNote],
    chord: Chord,
    *,
    style: str,
    hd: float,
    tension: float,
    phrase_index: int,
    note_index: int,
    bar_beats: float,
    total_end_beat: float,
    dynamic: float = 0.55,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> None:
    start = chord.start_beat
    duration = chord.duration
    bass_pc = chord.bass_pc if chord.bass_pc is not None else chord.root_pc
    bass = _bass_pitch(chord, bass_pc)
    velocity = _body_velocity(
        style,
        hd,
        tension,
        start,
        bar_beats=bar_beats,
        note_index=note_index,
        dynamic=dynamic,
        is_triple_34=is_triple_34,
    )

    # A single held bass note anchors every chord segment.  Ending just before
    # the next segment avoids retriggering a repeated root.
    _add(notes, bass, start, duration - 0.08, velocity, voice=VOICE_LEFT)

    tones = _tenor_tones(chord, bass)
    if not tones:
        return

    if style.startswith("intro") or style == "hymn":
        offsets = (0.0,) if is_triple_34 else (0.0, duration / 2.0)
        for offset in offsets:
            if offset >= duration - 0.1:
                continue
            length = (
                duration - offset - 0.05
                if is_triple_34
                else min(1.6, duration - offset - 0.05)
            )
            for tone in tones:
                _add(
                    notes,
                    tone,
                    start + offset,
                    length,
                    velocity - (0 if offset == 0 else 3),
                    voice=VOICE_LEFT,
                )
        return

    if style == "outro_sustain":
        length = duration - 0.08
        for tone in tones:
            _add(notes, tone, start, length, velocity, voice=VOICE_LEFT)
        if start + duration >= total_end_beat - 0.1:
            low = midi_pitch(bass_pc, 1)
            _add(notes, low, start, max(0.1, duration - 0.5), velocity - 4, voice=VOICE_LEFT)
        return

    if style == "pop_wide":
        offsets = (0.0,) if is_triple_34 else (0.0, bar_beats / 2.0)
        for offset in offsets:
            if offset >= duration - 0.1:
                continue
            for tone in tones:
                _add(
                    notes,
                    tone,
                    start + offset,
                    duration - offset - 0.05 if is_triple_34 else min(1.6, duration - offset - 0.05),
                    velocity,
                    voice=VOICE_LEFT,
                )
        return

    # ballad_arpeggio: quarter notes in low-density phrases, eighths when the
    # plan asks for a fuller phrase.  6/8 compound meter uses eighth-note slots
    # (6 for a full bar, or 3 per compound half-bar on mid-bar chord changes).
    # 3/4 triple meter uses 3 quarter-note slots (or 6 eighth-note slots).
    if is_compound_68:
        count = 6 if duration >= bar_beats - 0.1 else max(1, min(6, round(duration / 0.5)))
    elif is_triple_34:
        if duration >= bar_beats - 0.1:
            count = 6 if hd >= 1.5 else 3
        else:
            count = max(1, min(3, round(duration)))
    elif hd >= 1.5 and duration >= bar_beats - 0.1:
        count = 8
    elif duration >= bar_beats - 0.1:
        count = 4
    else:
        count = 2
    slot = duration / count
    patterns = (
        (0, 1, 2, 1, 0, 2, 1, 2),
        (0, 2, 1, 2, 0, 1, 2, 1),
    )
    pattern = patterns[phrase_index % 2]
    for step in range(count):
        tone = tones[pattern[step % len(pattern)] % len(tones)]
        if is_compound_68:
            is_strong = step % 3 == 0
        elif is_triple_34:
            is_strong = step == 0 or (count == 6 and step % 2 == 0)
        else:
            is_strong = step in (0, count // 2)
        accent = 3 if is_strong else -2
        _add(
            notes,
            tone,
            start + step * slot,
            slot * 0.82,
            velocity + accent,
            voice=VOICE_LEFT,
        )


def _guide_bars(
    plan: ArrangementPlan,
    *,
    body_bars: int,
    segments: Sequence[dict[str, object]],
) -> tuple[int, ...]:
    """Bars where the melody should enter in guide mode.

    The melody appears at every phrase opening and at cadence bars, plus the
    first bar of a user-annotated segment.  This keeps a clear guide without
    playing the whole tune in the right hand.
    """
    bars: set[int] = set()
    for phrase in plan.phrases:
        bars.add(max(1, min(body_bars, phrase.start_bar)))
        if phrase.cadence != "none":
            bars.add(max(1, min(body_bars, phrase.end_bar)))
    for segment in segments:
        try:
            start_bar = int(segment.get("start_bar", 0))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if start_bar > 0:
            bars.add(max(1, min(body_bars, start_bar)))
            if start_bar + 1 <= body_bars:
                bars.add(start_bar + 1)
    return tuple(sorted(bars))


def _guide_windows(
    parsed: SongScore,
    plan: ArrangementPlan,
    *,
    body_bars: int,
    segments: Sequence[dict[str, object]],
    bar_beats: float,
    source_windows: Sequence[BarPosition] | None = None,
) -> tuple[tuple[float, float], ...]:
    """Beat windows ``(start_beat, end_beat)`` anchored at each true phrase/segment head.

    Unlike bar-level filtering, this aligns the guide melody directly to each
    segment/phrase entry beat (including pickups / ``start_offset_beats``) and
    never leaks the previous phrase's ending notes in a pickup bar.
    """
    total_beats = parsed.total_beats
    windows: list[tuple[float, float]] = []

    def _bar_start(bar_num: int) -> tuple[float, float]:
        idx = max(1, min(body_bars, int(bar_num))) - 1
        if source_windows is not None and idx < len(source_windows):
            return float(source_windows[idx].start_beat), float(source_windows[idx].duration)
        return float(idx * bar_beats), float(bar_beats)

    # 1. Explicit phrase openings from lyrics / phrase_boundaries / melody rests
    phrase_starts: list[float] = []
    for marker in (parsed.metadata.get("phrase_boundaries") or ()):
        if isinstance(marker, dict) and "start_beat" in marker:
            try:
                phrase_starts.append(max(0.0, float(marker["start_beat"])))
            except (TypeError, ValueError):
                pass

    if not phrase_starts:
        lyrics = parsed.metadata.get("lyrics") or ()
        if isinstance(lyrics, list) and lyrics:
            primary_line = min(
                (int(item.get("line", 0)) for item in lyrics if isinstance(item, dict)),
                default=0,
            )
            expect_new = True
            for line in lyrics:
                if not isinstance(line, dict):
                    continue
                if int(line.get("line", 0)) != primary_line:
                    continue
                try:
                    bar_num = int(line.get("bar", 0))
                except (TypeError, ValueError):
                    continue
                if expect_new and 1 <= bar_num <= body_bars:
                    b_start, _ = _bar_start(bar_num)
                    _pk, offset = analyze_bar_pickup(parsed, bar_num)
                    phrase_starts.append(b_start + offset)
                    expect_new = False
                text = str(line.get("text", ""))
                if any(ch in text for ch in ("，", ",", "。", ".", "！", "!", "？", "?", "；", ";")):
                    expect_new = True

    if not phrase_starts:
        for phrase in plan.phrases:
            b_start, _ = _bar_start(phrase.start_bar)
            phrase_starts.append(b_start + float(getattr(phrase, "start_offset_beats", 0.0) or 0.0))

    for entry in phrase_starts:
        w_start = max(0.0, entry)
        w_end = min(total_beats, w_start + bar_beats)
        if w_end > w_start + EPS:
            windows.append((w_start, w_end))

    # 2. User-annotated segment heads (respecting start_offset_beats / auto pickup)
    for segment in segments:
        try:
            start_bar = int(segment.get("start_bar", 0))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if start_bar <= 0:
            continue
        b_start, b_dur = _bar_start(start_bar)
        try:
            offset = float(segment.get("start_offset_beats", 0.0) or 0.0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            offset = 0.0
        if offset <= EPS:
            _pk, offset = analyze_bar_pickup(parsed, start_bar)
        entry = b_start + max(0.0, min(offset, max(0.0, b_dur - 0.05)))
        w_end = min(total_beats, entry + bar_beats)
        if w_end > entry + EPS:
            windows.append((entry, w_end))

    # Merge overlapping guide windows
    if not windows:
        return ()
    windows.sort()
    merged: list[tuple[float, float]] = [windows[0]]
    for ws, we in windows[1:]:
        ps, pe = merged[-1]
        if ws <= pe + EPS:
            merged[-1] = (ps, max(pe, we))
        else:
            merged.append((ws, we))
    return tuple(merged)


def _melody_notes(
    parsed: SongScore,
    plan: ArrangementPlan,
    expression: ExpressionPlan | None,
    *,
    body_start_beat: float,
    body_bars: int,
    body_repeats: int,
    bar_beats: float,
    melody_mode: str,
    guide_bars: Sequence[int],
    guide_windows: Sequence[tuple[float, float]] = (),
    source_windows: Sequence[BarPosition] | None = None,
) -> tuple[list[MusicNote], int]:
    melody: list[MusicNote] = []
    legato_notes = 0
    selected_bars = set(guide_bars)
    source = parsed.timeline()
    for repeat_index in range(body_repeats):
        offset = body_start_beat + repeat_index * source.total_beats
        block: list[MusicNote] = []
        for index, note in enumerate(parsed.notes):
            note_start = note.start_beat
            note_end = note.start_beat + note.duration
            if source_windows is not None:
                body_bar = next(
                    (i + 1 for i, bar in enumerate(source_windows)
                     if bar.start_beat - 1e-9 <= note_start < bar.end_beat - 1e-9),
                    body_bars,
                )
            else:
                body_bar = int(note_start // bar_beats) + 1
            body_bar = max(1, min(body_bars, body_bar))
            if melody_mode == "guide":
                if guide_windows:
                    hit = next(
                        ((gs, ge) for gs, ge in guide_windows
                         if note_end > gs + EPS and note_start < ge - EPS),
                        None,
                    )
                    if hit is None:
                        continue
                    gs, _ge = hit
                    if note_start < gs - EPS:
                        note_start = gs
                elif body_bar not in selected_bars:
                    first_bar = body_bar
                    if source_windows is not None:
                        last_bar = next(
                            (i + 1 for i, bar in enumerate(source_windows)
                             if bar.start_beat - 1e-9 <= note_end - 1e-9 < bar.end_beat),
                            body_bars,
                        )
                    else:
                        last_bar = int((note_end - 1e-9) // bar_beats) + 1
                    last_bar = max(first_bar, min(body_bars, last_bar))
                    overlap = next(
                        (bar for bar in range(first_bar, last_bar + 1) if bar in selected_bars),
                        None,
                    )
                    if overlap is None:
                        continue
                    if source_windows is not None:
                        bar = source_windows[overlap - 1]
                        note_start = bar.start_beat
                        note_end = max(note_end, bar.end_beat)
                    else:
                        note_start = (overlap - 1) * bar_beats
                        note_end = max(note_end, note_start + 0.01)
                    body_bar = overlap
            phrase_expression = expression.at_beat(note_start) if expression else None
            dynamic = phrase_expression.dynamic if phrase_expression else 0.62
            phase = note_start % bar_beats
            accent = 4 if abs(phase) < 0.1 else 1 if abs(phase - bar_beats / 2) < 0.1 else 0
            velocity = dynamic_velocity(94.0, dynamic, accent=accent + ((index % 4) - 1))
            duration = note_end - note_start
            if phrase_expression and phrase_expression.articulation == "staccato":
                duration = max(0.12, duration * 0.72)
            block.append(
                replace(
                    note,
                    start_beat=offset + note_start,
                    duration=duration,
                    velocity=_clamp(velocity, 80, 112),
                    voice=VOICE_RIGHT,
                    voice_id=1,
                    role="melody",
                    source="score",
                )
            )
        block, connected = _apply_legato(block)
        legato_notes += connected
        melody.extend(block)
    return melody, legato_notes


def _right_tones(chord: Chord) -> list[int]:
    tones: list[int] = []
    for interval in CHORD_INTERVALS[chord.quality]:
        pitch = midi_pitch((chord.root_pc + interval) % 12, 4)
        while pitch > 84:
            pitch -= 12
        while pitch < 60:
            pitch += 12
        if pitch not in tones:
            tones.append(pitch)
    return sorted(tones)


def _add_right_comp(
    notes: list[MusicNote],
    chord: Chord,
    *,
    style: str,
    hd: float,
    tension: float,
    phrase_index: int,
    bar_start: float,
    bar_end: float,
    bar_beats: float,
    note_index: int,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> None:
    """Right-hand chord/arpeggio texture for bars without a melody note."""
    start = max(chord.start_beat, bar_start)
    end = min(chord.end_beat, bar_end)
    duration = end - start
    if duration <= 0.12:
        return
    tones = _right_tones(chord)
    if not tones:
        return
    # Keep the guide-line comp below the melody and in a warm mid register;
    # this is background, not a second lead voice.
    tones = sorted({tone - 12 if tone > 72 else tone for tone in tones})
    base = 46.0 + 8.0 * min(1.0, hd / 2.5) + 4.0 * tension
    if style == "outro_sustain":
        for tone in tones:
            _add(notes, tone, start, duration - 0.05, _clamp(base - 2, 44, 70), voice=VOICE_RIGHT)
        return
    if style == "pop_wide" or style == "hymn" or style.startswith("intro"):
        offsets = (0.0,)
        for offset in offsets:
            if offset >= duration - 0.1:
                continue
            for tone in tones:
                _add(
                    notes,
                    tone,
                    start + offset,
                    min(2.2, duration - offset - 0.05),
                    _clamp(base - (0 if offset == 0 else 2), 44, 70),
                    voice=VOICE_RIGHT,
                )
        return

    if is_compound_68:
        count = 6 if duration >= bar_beats - 0.1 else max(1, min(6, round(duration / 0.5)))
    elif is_triple_34:
        count = 3 if duration >= bar_beats - 0.1 else max(1, min(3, round(duration)))
    else:
        count = 4 if duration >= bar_beats - 0.1 else 2
    slot = duration / count
    patterns = ((0, 1, 2, 1, 0, 2, 1, 2), (0, 2, 1, 2, 0, 1, 2, 1))
    pattern = patterns[phrase_index % 2]
    for step in range(count):
        tone = tones[pattern[step % len(pattern)] % len(tones)]
        if is_compound_68:
            is_strong = step % 3 == 0
        elif is_triple_34:
            is_strong = step == 0
        else:
            is_strong = step in (0, count // 2)
        accent = 3 if is_strong else -2
        _add(
            notes,
            tone,
            start + step * slot,
            slot * 0.72,
            _clamp(base + accent, 44, 70),
            voice=VOICE_RIGHT,
        )


def _add_fill(
    notes: list[MusicNote],
    existing: Sequence[MusicNote],
    chord: Chord,
    expression: PhraseExpression,
    *,
    fill_start: float,
    fill_end: float,
    note_index: int,
) -> None:
    """Add a short cadence pickup only when the right hand is free."""
    if expression.fill == "none" or expression.fill_beats <= 0:
        return
    if fill_end - fill_start < 0.4:
        return
    if any(
        note.voice == VOICE_RIGHT
        and note.start_beat < fill_end - 1e-6
        and note.end_beat > fill_start + 1e-6
        for note in existing
    ):
        return
    tones = _right_tones(chord)
    if not tones:
        return
    if expression.fill == "scale":
        pitches = [tones[0], tones[1] if len(tones) > 1 else tones[0], tones[-1]]
    else:
        pitches = [tones[0], tones[-1], tones[-2] if len(tones) > 1 else tones[0]]
    step = (fill_end - fill_start) / max(1, len(pitches))
    for index, pitch in enumerate(pitches):
        _add(
            notes,
            pitch,
            fill_start + index * step,
            step * 0.8,
            _clamp(52 + 2 * (index + 1) + (note_index % 3), 50, 66),
            voice=VOICE_RIGHT,
        )


def _pedal_events(chords: Sequence[Chord], total_end: float) -> tuple[ControlChange, ...]:
    events: list[ControlChange] = []
    last_on: float | None = None
    for chord in chords:
        if chord.duration <= 0.2:
            continue
        if last_on is not None:
            # Release just before the new harmony, never at the same beat as
            # the previous pedal-down (some players drop same-beat CC pairs).
            release = min(chord.start_beat - 0.02, chord.start_beat - 0.001)
            release = max(last_on + 0.02, release)
            if release < chord.start_beat:
                events.append(ControlChange(beat=release, controller=64, value=0))
        events.append(ControlChange(beat=chord.start_beat, controller=64, value=127))
        last_on = chord.start_beat
    events.append(ControlChange(beat=max(0.0, total_end - 0.02), controller=64, value=0))
    return tuple(events)


def arrange_texture(
    parsed: SongScore,
    analysis: ChordAnalysis,
    chords: Sequence[Chord],
    *,
    intro_bars: int,
    body_bars: int,
    outro_bars: int,
    body_repeats: int,
    bar_beats: float,
    interlude_bars: int = 0,
    expression: bool = True,
    melody_mode: str = "throughout",
    segments: Sequence[dict[str, object]] = (),
    emotion: str = "neutral",
    motif_sections: bool = False,
    interlude_development: str = "quote",
    sequence_semitones: int | None = None,
    bar_windows: Sequence[BarPosition] | None = None,
    song_sections: bool = False,
) -> TextureArrangement:
    """Keep or guide the melody and add phrase-aware expression and accompaniment.

    ``chords`` must already describe the complete intro/body/outro timeline;
    the body is repeated ``body_repeats`` times.  In ``guide`` mode the right
    hand plays chord/arpeggio texture in bars without a melody entry, so the
    melody becomes a deliberate guide instead of a continuous part.
    """
    if body_repeats < 1:
        raise ValueError("body_repeats must be >= 1")
    if melody_mode not in ("throughout", "guide"):
        raise ValueError("melody_mode must be 'throughout' or 'guide'")
    profile = get_emotion(emotion)
    plan = apply_emotion(build_arrangement_plan(parsed, analysis=analysis), profile)
    expression_plan = (
        build_expression_plan(plan, bar_beats=bar_beats, emotion=profile)
        if expression
        else None
    )
    guide_bars = _guide_bars(plan, body_bars=body_bars, segments=segments) if melody_mode == "guide" else ()
    source_windows = parsed.timeline().bars
    guide_windows = (
        _guide_windows(
            parsed,
            plan,
            body_bars=body_bars,
            segments=segments,
            bar_beats=bar_beats,
            source_windows=source_windows,
        )
        if melody_mode == "guide"
        else ()
    )
    repeated_body_bars = body_bars * body_repeats
    if bar_windows is None:
        total_windows = intro_bars + repeated_body_bars + int(interlude_bars) + outro_bars
        windows = [(index * bar_beats, (index + 1) * bar_beats) for index in range(total_windows)]
    else:
        windows = [(bar.start_beat, bar.end_beat) for bar in bar_windows]
    body_start = windows[intro_bars][0] if intro_bars < len(windows) else 0.0
    body_end = windows[intro_bars + repeated_body_bars - 1][1]
    interlude_start = body_end
    outro_start = windows[intro_bars + repeated_body_bars + int(interlude_bars) - 1][1] if interlude_bars else body_end
    total_end = windows[-1][1]

    melody, legato_notes = _melody_notes(
        parsed,
        plan,
        expression_plan,
        body_start_beat=body_start,
        body_bars=body_bars,
        body_repeats=body_repeats,
        bar_beats=bar_beats,
        melody_mode=melody_mode,
        guide_bars=guide_bars,
        guide_windows=guide_windows,
        source_windows=source_windows,
    )

    motif_melody: list[MusicNote] = []
    intro_source: dict[str, object] | None = None
    use_closing_phrase_intro = (
        intro_bars > 0
        and not has_explicit_intro(parsed)
        and (song_sections or parsed.metadata.get("source_type") == "jianpu")
    )
    if use_closing_phrase_intro:
        closing = select_closing_intro_window(parsed, plan, target_bars=intro_bars)
        if closing is not None:
            src_start_bar, src_end_bar, _sb, _eb = closing
            src_count = src_end_bar - src_start_bar + 1
            closing_notes = list(
                motif_notes(
                    parsed,
                    bars=src_count,
                    start_beat=0.0,
                    max_end=body_start,
                    from_end=True,
                    source_start_bar=src_start_bar,
                )
            )
            closing_notes, intro_legato = _apply_legato(closing_notes)
            legato_notes += intro_legato
            motif_melody.extend(
                replace(
                    n,
                    velocity=_clamp(n.velocity * 0.85, 64, 88),
                    voice=VOICE_RIGHT,
                    voice_id=1,
                    role="intro",
                    source="score",
                )
                for n in closing_notes
            )
            intro_source = {
                "start_bar": src_start_bar,
                "end_bar": src_end_bar,
                "bars": src_count,
                "reason": "closing_phrase_melody",
            }
    if motif_sections:
        tonic, _mode = parse_key_name(parsed.key)
        if intro_bars > 0 and not use_closing_phrase_intro:
            motif_melody.extend(
                motif_notes(
                    parsed,
                    bars=min(2, intro_bars),
                    start_beat=0.0,
                    max_end=body_start,
                )
            )
        if outro_bars > 0:
            motif_melody.extend(
                motif_notes(
                    parsed,
                    bars=min(2, outro_bars),
                    start_beat=outro_start,
                    max_end=total_end,
                    from_end=True,
                    resolve_tonic=tonic,
                )
            )
    if motif_melody:
        melody = tuple(
            sorted((*melody, *motif_melody), key=lambda note: (note.start_beat, note.pitch))
        )

    # Which (repeat, body bar) pairs already have a melody note.
    played: set[tuple[int, int]] = set()
    source_total = parsed.total_beats
    for note in melody:
        relative = note.start_beat - body_start
        if relative < -1e-9 or relative >= repeated_body_bars * source_total:
            continue
        repeat = int(relative // source_total)
        in_body = relative - repeat * source_total
        first = next(
            (index + 1 for index, bar in enumerate(source_windows)
             if bar.start_beat - 1e-9 <= in_body < bar.end_beat - 1e-9),
            body_bars,
        )
        end = in_body + max(note.duration, 0.01) - 1e-9
        last = next(
            (index + 1 for index, bar in enumerate(source_windows)
             if bar.start_beat - 1e-9 <= end < bar.end_beat),
            body_bars,
        )
        for bar in range(first, last + 1):
            played.add((repeat, max(1, min(body_bars, bar))))

    right_comp: list[MusicNote] = []
    interlude_motif: list[MusicNote] = []
    interlude_source: dict[str, object] | None = None
    if interlude_bars:
        if interlude_development not in ("quote", "sequence"):
            raise ValueError("interlude_development must be 'quote' or 'sequence'")
        start_bar, motif_bars, reason, phrase_index, tension = select_interlude_phrase(
            plan, interlude_bars=int(interlude_bars)
        )
        if motif_bars:
            interlude_motif = list(
                motif_notes(
                    parsed,
                    bars=motif_bars,
                    start_beat=interlude_start,
                    max_end=outro_start,
                    source_start_bar=start_bar,
                )
            )
            interlude_source = {
                "start_bar": start_bar,
                "bars": motif_bars,
                "reason": reason,
                "phrase_index": phrase_index,
                "tension": round(tension, 4),
                "development": interlude_development,
                "sequence_semitones": (
                    sequence_semitones
                    if sequence_semitones is not None
                    else sequence_interval(analysis.key_signature)
                ),
            }
        if not interlude_motif:
            interlude_motif = list(
                motif_notes(
                    parsed,
                    bars=min(2, int(interlude_bars)),
                    start_beat=interlude_start,
                    max_end=outro_start,
                    from_end=True,
                )
            )
            interlude_source = {
                "start_bar": parsed.measures[-1].measure_number,
                "bars": min(2, int(interlude_bars)),
                "reason": "fallback: closing bars",
                "phrase_index": None,
                "tension": None,
            }
        if interlude_development == "sequence":
            interlude_motif = list(
                develop_motif(
                    interlude_motif,
                    max_end=outro_start,
                    sequence_semitones=(
                        sequence_semitones
                        if sequence_semitones is not None
                        else sequence_interval(analysis.key_signature)
                    ),
                )
            )
        interlude_motif = _avoid_overlap(interlude_motif, (*melody, *right_comp))
        right_comp.extend(interlude_motif)
    if melody_mode == "guide":
        for repeat in range(body_repeats):
            for body_bar in range(1, body_bars + 1):
                if (repeat, body_bar) in played:
                    continue
                window_index = intro_bars + repeat * body_bars + body_bar - 1
                bar_start, bar_end = windows[window_index]
                phrase = _phrase_for_bar(plan, body_bar)
                for chord in chords:
                    if chord.end_beat <= bar_start + EPS or chord.start_beat >= bar_end - EPS:
                        continue
                    _add_right_comp(
                        right_comp,
                        chord,
                        style=phrase.suggested_texture,
                        hd=phrase.suggested_hd,
                        tension=phrase.tension,
                        phrase_index=phrase.index,
                        bar_start=bar_start,
                        bar_end=bar_end,
                        bar_beats=bar_beats,
                        note_index=body_bar + repeat,
                        is_compound_68=(
                            parsed.time_signature.numerator == 6
                            and parsed.time_signature.denominator == 8
                        ),
                        is_triple_34=(
                            parsed.time_signature.numerator == 3
                            and parsed.time_signature.denominator == 4
                        ),
                    )

    fills = 0
    if expression_plan is not None:
        for repeat in range(body_repeats):
            for phrase_expression in expression_plan.phrases:
                if phrase_expression.fill == "none":
                    continue
                fill_end = body_start + repeat * source_total + phrase_expression.end_beat
                fill_start = fill_end - phrase_expression.fill_beats
                chord = next(
                    (
                        candidate
                        for candidate in chords
                        if candidate.start_beat <= fill_start + EPS
                        and candidate.end_beat > fill_start + EPS
                    ),
                    None,
                )
                if chord is None:
                    continue
                before = len(right_comp)
                _add_fill(
                    right_comp,
                    (*melody, *right_comp),
                    chord,
                    phrase_expression,
                    fill_start=max(0.0, fill_start),
                    fill_end=min(total_end, fill_end),
                    note_index=repeat * 10 + phrase_expression.phrase_index,
                )
                if len(right_comp) > before:
                    fills += 1

    accompaniment: list[MusicNote] = []
    for index, chord in enumerate(chords):
        if chord.start_beat >= interlude_start - EPS:
            style, hd, tension, phrase_index = "outro_sustain", 1.0, 0.3, 0
        elif chord.end_beat <= body_start + EPS:
            if use_closing_phrase_intro:
                style, hd, tension, phrase_index = "ballad_arpeggio", 1.5, 0.25, 0
            else:
                style, hd, tension, phrase_index = "intro_hymn", 0.9, 0.25, 0
        elif outro_bars == 0 and chord.start_beat >= body_end - bar_beats - EPS:
            style, hd, tension, phrase_index = "outro_sustain", 1.0, 0.3, 0
        else:
            body_bar = int((chord.start_beat - body_start) // bar_beats) + 1
            body_bar = max(1, min(body_bars, body_bar))
            phrase = _phrase_for_bar(plan, body_bar)
            style = phrase.suggested_texture
            hd = phrase.suggested_hd
            tension = phrase.tension
            phrase_index = phrase.index
        expression_phrase = expression_plan.at_beat(
            max(0.0, chord.start_beat - body_start) % source_total
        ) if expression_plan else None
        dynamic = expression_phrase.dynamic if expression_phrase else 0.55
        _add_accompaniment(
            accompaniment,
            chord,
            style=style,
            hd=hd,
            tension=tension,
            phrase_index=phrase_index,
            note_index=index,
            bar_beats=bar_beats,
            total_end_beat=total_end,
            dynamic=dynamic,
            is_compound_68=(
                parsed.time_signature.numerator == 6
                and parsed.time_signature.denominator == 8
            ),
            is_triple_34=(
                parsed.time_signature.numerator == 3
                and parsed.time_signature.denominator == 4
            ),
        )

    notes = _fix_same_pitch_overlaps((*melody, *right_comp, *accompaniment))
    pedal_events = (
        _pedal_events(chords, total_end)
        if expression_plan is not None
        and any(item.pedal for item in expression_plan.phrases)
        else ()
    )
    return TextureArrangement(
        notes=notes,
        melody=tuple(melody),
        accompaniment=tuple(accompaniment),
        plan=plan,
        legato_notes=legato_notes,
        right_hand_comp=tuple(right_comp),
        expression=expression_plan,
        pedal_events=pedal_events,
        melody_mode=melody_mode,
        guide_bars=guide_bars,
        motif_notes=tuple((*motif_melody, *interlude_motif)),
        intro_source=intro_source,
        interlude_source=interlude_source,
    )
