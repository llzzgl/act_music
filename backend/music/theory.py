"""Music theory primitives used by the rule-based arranger.

Only major-key material is needed for the first PoC, but the helpers are
generic over pitch class so later phases can reuse them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.models.song_score import QUALITY_SYMBOLS

#: Sharp spelling is used for display; enharmonic input is accepted on parse.
PITCH_CLASS_NAMES: tuple[str, ...] = (
    "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B",
)

NOTE_TO_PC: dict[str, int] = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "Fb": 4,
    "E#": 5, "F": 5, "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9,
    "A#": 10, "Bb": 10, "B": 11, "Cb": 11,
}

#: Semitone offsets from the chord root for every supported chord quality.
CHORD_INTERVALS: dict[str, tuple[int, ...]] = {
    "maj": (0, 4, 7),
    "min": (0, 3, 7),
    "dim": (0, 3, 6),
    "aug": (0, 4, 8),
    "dom7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "min7": (0, 3, 7, 10),
}

#: Degree offsets of the major scale in semitones.
MAJOR_SCALE_STEPS: tuple[int, ...] = (0, 2, 4, 5, 7, 9, 11)

#: Triad quality on each scale degree of a major key, index 0 = degree I.
MAJOR_DIATONIC_QUALITIES: tuple[str, ...] = (
    "maj", "min", "min", "maj", "maj", "min", "dim",
)

_CHORD_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)(maj7|m7|dim|aug|m|7|)\s*$")

_SUFFIX_TO_QUALITY: dict[str, str] = {
    "": "maj",
    "m": "min",
    "7": "dom7",
    "maj7": "maj7",
    "m7": "min7",
    "dim": "dim",
    "aug": "aug",
}


@dataclass(frozen=True)
class ChordSpec:
    """A parsed chord symbol: root pitch class + quality + display name."""

    root_pc: int
    quality: str
    symbol: str

    def __post_init__(self) -> None:
        if self.quality not in CHORD_INTERVALS:
            raise ValueError(f"unsupported chord quality {self.quality!r}")
        if not 0 <= self.root_pc <= 11:
            raise ValueError(f"root_pc must be 0..11, got {self.root_pc}")

    @property
    def intervals(self) -> tuple[int, ...]:
        return CHORD_INTERVALS[self.quality]

    @property
    def third_interval(self) -> int:
        return self.intervals[1]

    @property
    def fifth_interval(self) -> int:
        return self.intervals[2]

    @property
    def seventh_interval(self) -> int | None:
        return self.intervals[3] if len(self.intervals) > 3 else None


def pitch_class(name: str) -> int:
    """Convert a note name such as ``"C"``, ``"F#"`` or ``"Bb"`` to a pitch class."""
    key = name.strip()
    if key not in NOTE_TO_PC:
        raise ValueError(
            f"unknown note name {name!r}; expected one of "
            f"{sorted(NOTE_TO_PC)}"
        )
    return NOTE_TO_PC[key]


def midi_pitch(root_pc: int, octave: int) -> int:
    """Build a MIDI pitch from a pitch class and a scientific octave number.

    ``midi_pitch(0, 4) == 60`` (middle C).
    """
    if not 0 <= root_pc <= 11:
        raise ValueError(f"root_pc must be 0..11, got {root_pc}")
    pitch = 12 * (octave + 1) + root_pc
    if not 0 <= pitch <= 127:
        raise ValueError(f"octave {octave} is outside the MIDI range for pitch class {root_pc}")
    return pitch


def parse_chord(symbol: str) -> ChordSpec:
    """Parse a chord symbol such as ``C``, ``Am``, ``G7`` or ``F#m7``."""
    match = _CHORD_RE.match(symbol)
    if not match:
        raise ValueError(
            f"invalid chord symbol {symbol!r}; examples: C, Am, F, G7, Bbmaj7"
        )
    letter, accidental, suffix = match.groups()
    name = letter.upper() + accidental
    quality = _SUFFIX_TO_QUALITY[suffix]
    root_pc = pitch_class(name)
    return ChordSpec(root_pc=root_pc, quality=quality, symbol=chord_symbol(root_pc, quality))


def chord_symbol(root_pc: int, quality: str) -> str:
    """Build a display symbol such as ``"Am"`` from a root pitch class."""
    if quality not in QUALITY_SYMBOLS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    return f"{PITCH_CLASS_NAMES[root_pc]}{QUALITY_SYMBOLS[quality]}"


def chord_pitches(root_pc: int, quality: str, octave: int) -> list[int]:
    """Return the chord tones in root position, lowest note at ``octave``."""
    if quality not in CHORD_INTERVALS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    root = midi_pitch(root_pc, octave)
    pitches = [root + interval for interval in CHORD_INTERVALS[quality]]
    if pitches[-1] > 127:
        raise ValueError(
            f"chord {chord_symbol(root_pc, quality)} at octave {octave} exceeds MIDI range"
        )
    return pitches


def major_scale(root_pc: int, octave: int) -> list[int]:
    """Return one octave of the major scale, tonic repeated at the top."""
    tonic = midi_pitch(root_pc, octave)
    pitches = [tonic + step for step in MAJOR_SCALE_STEPS]
    pitches.append(tonic + 12)
    if pitches[-1] > 127:
        raise ValueError(
            f"scale on pitch class {root_pc} at octave {octave} exceeds MIDI range"
        )
    return pitches


def diatonic_chord(tonic_pc: int, degree: int, octave: int = 4) -> ChordSpec:
    """Return the diatonic triad on a 1-based scale degree of a major key."""
    if not 1 <= degree <= 7:
        raise ValueError(f"scale degree must be 1..7, got {degree}")
    root_pc = (tonic_pc + MAJOR_SCALE_STEPS[degree - 1]) % 12
    quality = MAJOR_DIATONIC_QUALITIES[degree - 1]
    return ChordSpec(root_pc=root_pc, quality=quality, symbol=chord_symbol(root_pc, quality))


def key_pitch_class(key: str) -> int:
    """Resolve a major key name to its tonic pitch class.

    Minor keys are intentionally rejected for arranging for now: the rule-based
    arranger only defines major-key harmony. Score parsing is decoupled from
    this limit and keeps minor keys intact.
    """
    tonic, mode = parse_key_name(key)
    if mode != "major":
        raise ValueError(
            f"minor key {key!r} is not supported yet; arranging only supports major keys"
        )
    return tonic


_KEY_RE = re.compile(
    r"^\s*([A-Ga-g])([#b]?)\s*(major|maj|minor|min|m)?\s*$", re.IGNORECASE
)


def parse_key_name(key: str) -> tuple[int, str]:
    """Parse a key name into ``(tonic_pitch_class, mode)``.

    Accepted spellings: ``C``, ``F major``, ``Bb``, ``A minor``, ``F#m``.
    """
    match = _KEY_RE.match(key)
    if not match:
        raise ValueError(
            f"invalid key name {key!r}; examples: C, F major, Bb, A minor, F#m"
        )
    letter, accidental, suffix = match.groups()
    name = letter.upper() + accidental
    minor = (suffix or "").lower() in ("m", "minor", "min")
    return pitch_class(name), "minor" if minor else "major"


def key_tonic_from_fifths(fifths: int, mode: str) -> int:
    """Resolve a MusicXML key signature (number of sharps/flats) to a tonic."""
    if not -7 <= fifths <= 7:
        raise ValueError(f"fifths must be -7..7, got {fifths}")
    if mode == "major":
        return (7 * fifths) % 12
    if mode == "minor":
        return (7 * fifths + 9) % 12
    raise ValueError(f"mode must be 'major' or 'minor', got {mode!r}")


def major_scale_pitch_classes(tonic_pc: int) -> tuple[int, ...]:
    """Return the seven pitch classes of a major key."""
    if not 0 <= tonic_pc <= 11:
        raise ValueError(f"tonic_pc must be 0..11, got {tonic_pc}")
    return tuple((tonic_pc + step) % 12 for step in MAJOR_SCALE_STEPS)
