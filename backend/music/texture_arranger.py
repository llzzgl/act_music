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
    MusicNote,
    SongScore,
)
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.theory import CHORD_INTERVALS, midi_pitch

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
) -> int:
    if style.startswith("intro"):
        base = 40.0
    elif style == "outro_sustain":
        base = 43.0
    else:
        base = 48.0 + 10.0 * min(1.0, hd / 2.5) + 5.0 * tension
    phase = start_beat % bar_beats
    accent = 5 if abs(phase) < 0.1 else 2 if abs(phase - bar_beats / 2) < 0.1 else -3
    human = (note_index * 7) % 5 - 2
    return _clamp(base + accent + human, 38, 68)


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
    )

    # A single held bass note anchors every chord segment.  Ending just before
    # the next segment avoids retriggering a repeated root.
    _add(notes, bass, start, duration - 0.08, velocity, voice=VOICE_LEFT)

    tones = _tenor_tones(chord, bass)
    if not tones:
        return

    if style.startswith("intro") or style == "hymn":
        for offset in (0.0, duration / 2.0):
            if offset >= duration - 0.1:
                continue
            length = min(1.6, duration - offset - 0.05)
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
        for offset in (0.0, bar_beats / 2.0):
            if offset >= duration - 0.1:
                continue
            for tone in tones:
                _add(
                    notes,
                    tone,
                    start + offset,
                    min(1.6, duration - offset - 0.05),
                    velocity,
                    voice=VOICE_LEFT,
                )
        return

    # ballad_arpeggio: quarter notes in low-density phrases, eighths when the
    # plan asks for a fuller phrase.  A/B order keeps repeated phrases alive.
    if hd >= 1.5 and duration >= bar_beats - 0.1:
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
        accent = 3 if step in (0, count // 2) else -2
        _add(
            notes,
            tone,
            start + step * slot,
            slot * 0.82,
            velocity + accent,
            voice=VOICE_LEFT,
        )


def _melody_notes(
    parsed: SongScore,
    plan: ArrangementPlan,
    *,
    body_start_beat: float,
    body_bars: int,
    body_repeats: int,
    bar_beats: float,
) -> tuple[list[MusicNote], int]:
    melody: list[MusicNote] = []
    legato_notes = 0
    for repeat_index in range(body_repeats):
        offset = body_start_beat + repeat_index * body_bars * bar_beats
        block: list[MusicNote] = []
        for index, note in enumerate(parsed.notes):
            body_bar = int(note.start_beat // bar_beats) + 1
            body_bar = max(1, min(body_bars, body_bar))
            phrase = _phrase_for_bar(plan, body_bar)
            phase = note.start_beat % bar_beats
            accent = 4 if abs(phase) < 0.1 else 1 if abs(phase - bar_beats / 2) < 0.1 else 0
            velocity = 91 + 7 * phrase.tension + accent + ((index % 4) - 1)
            block.append(
                replace(
                    note,
                    start_beat=offset + note.start_beat,
                    velocity=_clamp(velocity, 84, 106),
                    voice=VOICE_RIGHT,
                    voice_id=1,
                )
            )
        block, connected = _apply_legato(block)
        legato_notes += connected
        melody.extend(block)
    return melody, legato_notes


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
) -> TextureArrangement:
    """Keep the melody and add phrase-aware left-hand accompaniment.

    ``chords`` must already describe the complete intro/body/outro timeline;
    the body is repeated ``body_repeats`` times.  The returned notes use only
    the two performance voices, so ``SongScore`` can build its two tracks.
    """
    if body_repeats < 1:
        raise ValueError("body_repeats must be >= 1")
    plan = build_arrangement_plan(parsed, analysis=analysis)
    body_start = intro_bars * bar_beats
    repeated_body_bars = body_bars * body_repeats
    body_end = body_start + repeated_body_bars * bar_beats
    total_end = body_end + outro_bars * bar_beats

    melody, legato_notes = _melody_notes(
        parsed,
        plan,
        body_start_beat=body_start,
        body_bars=body_bars,
        body_repeats=body_repeats,
        bar_beats=bar_beats,
    )

    accompaniment: list[MusicNote] = []
    for index, chord in enumerate(chords):
        if chord.start_beat >= body_end - EPS:
            style, hd, tension, phrase_index = "outro_sustain", 1.0, 0.3, 0
        elif chord.end_beat <= body_start + EPS:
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
        )

    notes = tuple(sorted((*melody, *accompaniment), key=lambda n: (n.start_beat, n.pitch)))
    return TextureArrangement(
        notes=notes,
        melody=tuple(melody),
        accompaniment=tuple(accompaniment),
        plan=plan,
        legato_notes=legato_notes,
    )
