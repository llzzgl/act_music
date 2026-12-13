"""Rule-based piano accompaniment patterns.

Three patterns are required by phase 1:

``block``
    Both hands strike the chord together on the strong beats while the left
    hand holds the root.
``arpeggio``
    The right hand unfolds the chord in eighths (root, third, fifth, octave)
    over a sustained left-hand root.
``bass_chord``
    Left-hand root on beats 1 and 3, right-hand chord stabs on beats 2 and 4.

Every function returns absolute-beat :class:`MusicNote` objects that stay inside
their chord's bar. ``arrange_final_chord`` produces the sustained tonic used to
close the outro.
"""

from __future__ import annotations

from collections.abc import Sequence

from backend.models.song_score import (
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
    Chord,
    Hand,
    MusicNote,
)
from backend.music.theory import chord_pitches

PATTERNS: tuple[str, ...] = ("block", "arpeggio", "bass_chord")

#: Fraction of the nominal slot used for the note, leaving a small gap so the
#: piano does not smear repeated chords together.
_ARTICULATION = 0.9


def _clamp_velocity(value: float) -> int:
    return max(1, min(127, round(value)))


def _rh_velocity(config: ArrangementConfig, scale: float) -> int:
    return _clamp_velocity(config.velocity * scale)


def _lh_velocity(config: ArrangementConfig, scale: float) -> int:
    # The bass sits slightly under the right hand for a natural balance.
    return _clamp_velocity(config.velocity * scale * 0.85)


def _bass_pitch(chord: Chord, octave: int) -> int:
    root_pc = chord.bass_pc if chord.bass_pc is not None else chord.root_pc
    from backend.music.theory import midi_pitch

    return midi_pitch(root_pc, octave)


def _block(
    chord: Chord,
    config: ArrangementConfig,
    scale: float,
    density: float = 1.0,
    *,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> list[MusicNote]:
    bar = chord.duration
    half = bar / 2.0
    notes: list[MusicNote] = []

    if is_compound_68:
        if density >= 2.2:
            count = max(1, min(6, round(bar / 0.5)))
            slot = bar / count
            offsets = tuple(slot * index for index in range(count))
        elif density >= 1.05 and bar >= 2.5:
            offsets = (0.0, half)
            slot = half
        else:
            offsets = (0.0,)
            slot = bar
    elif is_triple_34:
        if density >= 1.35 and bar >= 2.5:
            beat = bar / 3.0
            offsets = (0.0, beat, 2.0 * beat)
            slot = beat
        else:
            offsets = (0.0,)
            slot = bar
    elif density >= 2.2:
        offsets = tuple(bar * index / 4.0 for index in range(4))
        slot = bar / 4.0
    elif density >= 1.05:
        offsets = (0.0, half)
        slot = half
    else:
        offsets = (0.0,)
        slot = bar
    for offset in offsets:
        for pitch in chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave):
            notes.append(
                MusicNote(
                    pitch=pitch,
                    start_beat=chord.start_beat + offset,
                    duration=slot * _ARTICULATION,
                    velocity=_rh_velocity(config, scale),
                    voice=VOICE_RIGHT,
                )
            )

    notes.append(
        MusicNote(
            pitch=_bass_pitch(chord, config.left_hand_octave),
            start_beat=chord.start_beat,
            duration=bar,
            velocity=_lh_velocity(config, scale),
            voice=VOICE_LEFT,
        )
    )
    return notes


def _arpeggio(
    chord: Chord,
    config: ArrangementConfig,
    scale: float,
    density: float = 1.0,
    *,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> list[MusicNote]:
    bar = chord.duration
    from backend.music.theory import CHORD_INTERVALS

    intervals = CHORD_INTERVALS[chord.quality]
    if is_compound_68:
        eighths = max(1, min(6, round(bar / 0.5)))
        if density >= 2.2:
            count = eighths * 2
            accent_period = 6
        elif density >= 1.05:
            count = eighths
            accent_period = 3
        else:
            count = 2 if bar >= 2.5 else 1
            accent_period = 1
        shape = [0, intervals[1], intervals[2], 12, intervals[2], intervals[1]]
    elif is_triple_34:
        if density >= 2.2:
            count = 12
            accent_period = 4
            shape = [0, intervals[1], intervals[2], 12]
        elif density >= 1.35:
            count = 6
            accent_period = 2
            shape = [0, intervals[1], intervals[2], 12, intervals[2], intervals[1]]
        else:
            count = 3
            accent_period = 3
            shape = [0, intervals[1], intervals[2]]
    else:
        count = 16 if density >= 2.2 else (8 if density >= 1.35 else 4)
        accent_period = 4
        shape = [0, intervals[1], intervals[2], 12]
    slot = bar / count
    root = chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave)[0]

    notes: list[MusicNote] = []
    for index in range(count):
        pitch = root + shape[index % len(shape)]
        if pitch > 127:
            raise ValueError(
                f"arpeggio on {chord.symbol} exceeds the MIDI range at octave "
                f"{config.right_hand_octave}"
            )
        is_strong = index % accent_period == 0
        notes.append(
            MusicNote(
                pitch=pitch,
                start_beat=chord.start_beat + index * slot,
                duration=slot * _ARTICULATION,
                velocity=_rh_velocity(config, scale * 1.05 if is_strong else scale),
                voice=VOICE_RIGHT,
            )
        )

    notes.append(
        MusicNote(
            pitch=_bass_pitch(chord, config.left_hand_octave),
            start_beat=chord.start_beat,
            duration=bar,
            velocity=_lh_velocity(config, scale),
            voice=VOICE_LEFT,
        )
    )
    return notes


def _bass_chord(
    chord: Chord,
    config: ArrangementConfig,
    scale: float,
    density: float = 1.0,
    *,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> list[MusicNote]:
    bar = chord.duration
    half = bar / 2.0
    notes: list[MusicNote] = []

    if is_compound_68:
        eighths = max(1, min(6, round(bar / 0.5)))
        slot = bar / eighths
        bass_offsets = (0.0, half) if bar >= 2.5 else (0.0,)
        bass_dur = (half if bar >= 2.5 else bar) * _ARTICULATION
        for offset in bass_offsets:
            notes.append(
                MusicNote(
                    pitch=_bass_pitch(chord, config.left_hand_octave),
                    start_beat=chord.start_beat + offset,
                    duration=bass_dur,
                    velocity=_lh_velocity(config, scale),
                    voice=VOICE_LEFT,
                )
            )
        if density >= 2.2:
            rh_offsets = tuple(slot * index for index in range(eighths))
        else:
            rh_offsets = tuple(
                slot * index for index in range(eighths) if index % 3 != 0
            )
            if not rh_offsets:
                rh_offsets = (0.0,)
        rh_dur = slot * _ARTICULATION
    elif is_triple_34:
        beat = bar / 3.0
        notes.append(
            MusicNote(
                pitch=_bass_pitch(chord, config.left_hand_octave),
                start_beat=chord.start_beat,
                duration=bar * _ARTICULATION,
                velocity=_lh_velocity(config, scale),
                voice=VOICE_LEFT,
            )
        )
        if density >= 2.2 and bar >= 2.5:
            rh_offsets = (0.0, beat, 2.0 * beat)
        elif bar >= 2.5:
            rh_offsets = (beat, 2.0 * beat)
        else:
            rh_offsets = (0.0,)
        rh_dur = (beat if bar >= 2.5 else bar) * _ARTICULATION
    else:
        quarter = bar / 4.0
        for offset in (0.0, half):
            notes.append(
                MusicNote(
                    pitch=_bass_pitch(chord, config.left_hand_octave),
                    start_beat=chord.start_beat + offset,
                    duration=half * _ARTICULATION,
                    velocity=_lh_velocity(config, scale),
                    voice=VOICE_LEFT,
                )
            )
        rh_offsets = (
            (0.0, quarter, quarter * 2.0, quarter * 3.0)
            if density >= 2.2
            else (quarter, 3 * quarter)
        )
        rh_dur = quarter * _ARTICULATION

    for offset in rh_offsets:
        for pitch in chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave):
            notes.append(
                MusicNote(
                    pitch=pitch,
                    start_beat=chord.start_beat + offset,
                    duration=rh_dur,
                    velocity=_rh_velocity(config, scale),
                    voice=VOICE_RIGHT,
                )
            )
    return notes


_PATTERN_FUNCTIONS = {
    "block": _block,
    "arpeggio": _arpeggio,
    "bass_chord": _bass_chord,
}


def arrange_chord(
    chord: Chord,
    config: ArrangementConfig,
    *,
    velocity_scale: float = 1.0,
    density: float = 1.5,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> list[MusicNote]:
    """Arrange one chord bar with the configured pattern.

    ``chord.duration`` is treated as the bar length, so the rhythm adapts to
    the time signature instead of being hard-coded to 4/4.
    """
    if chord.duration <= 0:
        raise ValueError(f"chord {chord.symbol!r} has non-positive duration")
    try:
        pattern = _PATTERN_FUNCTIONS[config.pattern]
    except KeyError as exc:  # pragma: no cover - guarded by ArrangementConfig
        raise ValueError(f"unsupported pattern {config.pattern!r}") from exc
    return pattern(
        chord,
        config,
        max(0.0, velocity_scale),
        density,
        is_compound_68=is_compound_68,
        is_triple_34=is_triple_34,
    )


def arrange_final_chord(
    chord: Chord,
    config: ArrangementConfig,
    *,
    velocity_scale: float = 1.0,
) -> list[MusicNote]:
    """Close the piece with a sustained tonic chord and a low root octave."""
    bar = chord.duration
    notes: list[MusicNote] = []

    for pitch in chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave):
        notes.append(
            MusicNote(
                pitch=pitch,
                start_beat=chord.start_beat,
                duration=bar,
                velocity=_rh_velocity(config, velocity_scale),
                voice=VOICE_RIGHT,
            )
        )

    low_root = _bass_pitch(chord, config.final_bass_octave)
    middle_root = _bass_pitch(chord, config.left_hand_octave)
    for pitch in (low_root, middle_root):
        notes.append(
            MusicNote(
                pitch=pitch,
                start_beat=chord.start_beat,
                duration=bar,
                velocity=_lh_velocity(config, velocity_scale),
                voice=VOICE_LEFT,
            )
        )
    return notes


def arrange_progression(
    chords: Sequence[Chord],
    config: ArrangementConfig,
    *,
    velocity_scale: float = 1.0,
    final_chord: bool = False,
    densities: Sequence[float] | None = None,
    is_compound_68: bool = False,
    is_triple_34: bool = False,
) -> list[MusicNote]:
    """Arrange a chord sequence; optionally sustain the last chord as an ending.

    ``densities`` (one value per chord) thins low-density sections and keeps the
    full pattern at energetic ones.
    """
    notes: list[MusicNote] = []
    for index, chord in enumerate(chords):
        density = (
            densities[index]
            if densities is not None and index < len(densities)
            else 1.5
        )
        if final_chord and index == len(chords) - 1:
            notes.extend(arrange_final_chord(chord, config, velocity_scale=velocity_scale))
        else:
            notes.extend(
                arrange_chord(
                    chord,
                    config,
                    velocity_scale=velocity_scale,
                    density=density,
                    is_compound_68=is_compound_68,
                    is_triple_34=is_triple_34,
                )
            )
    return notes


def split_by_hand(notes: Sequence[MusicNote]) -> dict[Hand, list[MusicNote]]:
    """Group notes into right/left hand buckets, preserving order."""
    right = [note for note in notes if note.voice == VOICE_RIGHT]
    left = [note for note in notes if note.voice == VOICE_LEFT]
    return {Hand.RIGHT: right, Hand.LEFT: left}
