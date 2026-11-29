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
    chord: Chord, config: ArrangementConfig, scale: float, density: float = 1.0
) -> list[MusicNote]:
    bar = chord.duration
    half = bar / 2.0
    notes: list[MusicNote] = []

    if density >= 2.2:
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
    chord: Chord, config: ArrangementConfig, scale: float, density: float = 1.0
) -> list[MusicNote]:
    bar = chord.duration
    count = 16 if density >= 2.2 else (8 if density >= 1.35 else 4)
    slot = bar / count
    root = chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave)[0]
    # Root, third, fifth, octave —the classic one-octave broken chord.
    from backend.music.theory import CHORD_INTERVALS

    intervals = CHORD_INTERVALS[chord.quality]
    shape = [0, intervals[1], intervals[2], 12]

    notes: list[MusicNote] = []
    for index in range(count):
        pitch = root + shape[index % len(shape)]
        if pitch > 127:
            raise ValueError(
                f"arpeggio on {chord.symbol} exceeds the MIDI range at octave "
                f"{config.right_hand_octave}"
            )
        notes.append(
            MusicNote(
                pitch=pitch,
                start_beat=chord.start_beat + index * slot,
                duration=slot * _ARTICULATION,
                velocity=_rh_velocity(config, scale if index % 4 else scale * 1.05),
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
    chord: Chord, config: ArrangementConfig, scale: float, density: float = 1.0
) -> list[MusicNote]:
    bar = chord.duration
    half = bar / 2.0
    quarter = bar / 4.0
    notes: list[MusicNote] = []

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

    offsets = (
        (0.0, quarter, quarter * 2.0, quarter * 3.0)
        if density >= 2.2
        else (quarter, 3 * quarter)
    )
    for offset in offsets:
        for pitch in chord_pitches(chord.root_pc, chord.quality, config.right_hand_octave):
            notes.append(
                MusicNote(
                    pitch=pitch,
                    start_beat=chord.start_beat + offset,
                    duration=quarter * _ARTICULATION,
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
    return pattern(chord, config, max(0.0, velocity_scale), density)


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
                    chord, config, velocity_scale=velocity_scale, density=density
                )
            )
    return notes


def split_by_hand(notes: Sequence[MusicNote]) -> dict[Hand, list[MusicNote]]:
    """Group notes into right/left hand buckets, preserving order."""
    right = [note for note in notes if note.voice == VOICE_RIGHT]
    left = [note for note in notes if note.voice == VOICE_LEFT]
    return {Hand.RIGHT: right, Hand.LEFT: left}
