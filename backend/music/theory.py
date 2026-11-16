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
    "m7b5": (0, 3, 6, 10),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
}

#: Degree offsets of the major scale in semitones.
MAJOR_SCALE_STEPS: tuple[int, ...] = (0, 2, 4, 5, 7, 9, 11)

#: Degree offsets of the natural minor scale in semitones.
NATURAL_MINOR_STEPS: tuple[int, ...] = (0, 2, 3, 5, 7, 8, 10)

#: Degree offsets of the harmonic minor scale in semitones.
HARMONIC_MINOR_STEPS: tuple[int, ...] = (0, 2, 3, 5, 7, 8, 11)

#: Triad quality on each scale degree of a major key, index 0 = degree I.
MAJOR_DIATONIC_QUALITIES: tuple[str, ...] = (
    "maj", "min", "min", "maj", "maj", "min", "dim",
)

#: Triad qualities of the natural minor scale (i, ii°, III, iv, v, VI, VII).
NATURAL_MINOR_DIATONIC_QUALITIES: tuple[str, ...] = (
    "min", "dim", "maj", "min", "min", "maj", "maj",
)

#: Triad qualities of the harmonic minor scale (i, ii°, III+, iv, V, VI, vii°).
HARMONIC_MINOR_DIATONIC_QUALITIES: tuple[str, ...] = (
    "min", "dim", "aug", "min", "maj", "maj", "dim",
)

#: Supported scale modes for harmony analysis / arranging.
MODE_STEPS: dict[str, tuple[int, ...]] = {
    "major": MAJOR_SCALE_STEPS,
    "natural_minor": NATURAL_MINOR_STEPS,
    "harmonic_minor": HARMONIC_MINOR_STEPS,
}

MODE_QUALITIES: dict[str, tuple[str, ...]] = {
    "major": MAJOR_DIATONIC_QUALITIES,
    "natural_minor": NATURAL_MINOR_DIATONIC_QUALITIES,
    "harmonic_minor": HARMONIC_MINOR_DIATONIC_QUALITIES,
}

#: Seventh-chord quality on each degree. ``None`` means the mode does not offer a
#: supported seventh chord there, so only the triad is a candidate.
MAJOR_SEVENTH_QUALITIES: tuple[str | None, ...] = (
    "maj7", "min7", "min7", "maj7", "dom7", "min7", "m7b5",
)

NATURAL_MINOR_SEVENTH_QUALITIES: tuple[str | None, ...] = (
    "min7", "m7b5", "maj7", "min7", "min7", "maj7", "dom7",
)

#: Harmonic minor: III+ and vii°7 are outside the supported quality set.
HARMONIC_MINOR_SEVENTH_QUALITIES: tuple[str | None, ...] = (
    "min7", "m7b5", None, "min7", "dom7", "maj7", None,
)

MODE_SEVENTH_QUALITIES: dict[str, tuple[str | None, ...]] = {
    "major": MAJOR_SEVENTH_QUALITIES,
    "natural_minor": NATURAL_MINOR_SEVENTH_QUALITIES,
    "harmonic_minor": HARMONIC_MINOR_SEVENTH_QUALITIES,
}

_CHORD_RE = re.compile(r"^\s*([A-Ga-g])([#b]?)(maj7|m7b5|m7|sus2|sus4|dim|aug|m|7|)\s*$")
_CHORD_SYMBOL_RE = re.compile(
    r"^\s*([A-Ga-g])([#b]?)(maj7|m7b5|m7|sus2|sus4|dim|aug|m|7|)"
    r"(?:\s*/\s*([A-Ga-g])([#b]?))?\s*$"
)

_SUFFIX_TO_QUALITY: dict[str, str] = {
    "": "maj",
    "m": "min",
    "7": "dom7",
    "maj7": "maj7",
    "m7": "min7",
    "m7b5": "m7b5",
    "dim": "dim",
    "aug": "aug",
    "sus2": "sus2",
    "sus4": "sus4",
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


def parse_chord_symbol(symbol: str) -> tuple[ChordSpec, int | None, int]:
    """Parse a chord symbol, including slash-bass notation.

    Returns ``(spec, bass_pc, inversion)``.  ``bass_pc`` is ``None`` for root
    position; a slash bass that is not a chord tone (e.g. ``E/A``) keeps
    ``inversion=0`` while still recording the requested bass pitch class.  The
    spec's ``symbol`` is the display form, preserving a non-chord slash bass.
    """
    match = _CHORD_SYMBOL_RE.match(symbol)
    if not match:
        raise ValueError(
            f"invalid chord symbol {symbol!r}; examples: C, Am, F, G7, D/A, E/G#"
        )
    letter, accidental, suffix, bass_letter, bass_accidental = match.groups()
    root_pc = pitch_class(letter.upper() + accidental)
    quality = _SUFFIX_TO_QUALITY[suffix]
    if not bass_letter:
        return ChordSpec(root_pc=root_pc, quality=quality, symbol=chord_symbol(root_pc, quality)), None, 0

    bass_pc = pitch_class(bass_letter.upper() + (bass_accidental or ""))
    intervals = CHORD_INTERVALS[quality]
    relative = (bass_pc - root_pc) % 12
    if relative in intervals:
        inversion = intervals.index(relative)
        return (
            ChordSpec(
                root_pc=root_pc,
                quality=quality,
                symbol=chord_symbol(root_pc, quality, inversion),
            ),
            bass_pc,
            inversion,
        )
    base = chord_symbol(root_pc, quality)
    return (
        ChordSpec(
            root_pc=root_pc,
            quality=quality,
            symbol=f"{base}/{PITCH_CLASS_NAMES[bass_pc]}",
        ),
        bass_pc,
        0,
    )


def chord_bass_pc(root_pc: int, quality: str, inversion: int = 0) -> int:
    """Pitch class of the chord tone that sits in the bass for an inversion."""
    if quality not in CHORD_INTERVALS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    intervals = CHORD_INTERVALS[quality]
    if not 0 <= inversion < len(intervals):
        raise ValueError(
            f"inversion must be 0..{len(intervals) - 1} for {quality!r}, got {inversion}"
        )
    return (root_pc + intervals[inversion]) % 12


def chord_symbol(root_pc: int, quality: str, inversion: int = 0) -> str:
    """Build a display symbol such as ``"Am"`` or ``"C/E"``.

    Inversions add a slash bass (``"C/E"``, ``"C/G"``); the root position keeps
    the plain symbol so existing callers and reports stay readable.
    """
    if quality not in QUALITY_SYMBOLS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    base = f"{PITCH_CLASS_NAMES[root_pc]}{QUALITY_SYMBOLS[quality]}"
    if inversion == 0:
        return base
    bass = chord_bass_pc(root_pc, quality, inversion)
    return f"{base}/{PITCH_CLASS_NAMES[bass]}"


def chord_pitches(root_pc: int, quality: str, octave: int, inversion: int = 0) -> list[int]:
    """Return chord tones voiced from the requested inversion.

    ``inversion=0`` is root position; ``1`` puts the third in the bass,
    ``2`` the fifth (and ``3`` the seventh for seventh chords).  The returned
    pitches are sorted ascending starting at the bass tone.
    """
    if quality not in CHORD_INTERVALS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    intervals = CHORD_INTERVALS[quality]
    if not 0 <= inversion < len(intervals):
        raise ValueError(
            f"inversion must be 0..{len(intervals) - 1} for {quality!r}, got {inversion}"
        )
    root = midi_pitch(root_pc, octave)
    pitches = sorted(
        root + interval + (12 if index < inversion else 0)
        for index, interval in enumerate(intervals)
    )
    if pitches[-1] > 127:
        raise ValueError(
            f"chord {chord_symbol(root_pc, quality, inversion)} at octave {octave} "
            "exceeds MIDI range"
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


def normalize_mode(mode: str) -> str:
    """Map user/parser spellings to the three supported harmony modes."""
    key = mode.strip().lower().replace("-", "_").replace(" ", "_")
    if key in ("major", "maj", "ionian"):
        return "major"
    if key in ("minor", "natural_minor", "aeolian"):
        return "natural_minor"
    if key in ("harmonic_minor", "harmonic"):
        return "harmonic_minor"
    raise ValueError(
        f"unsupported mode {mode!r}; expected major, natural_minor or harmonic_minor"
    )


def scale_steps(mode: str = "major") -> tuple[int, ...]:
    """Semitone offsets of the requested scale from its tonic."""
    return MODE_STEPS[normalize_mode(mode)]


def diatonic_chord(
    tonic_pc: int,
    degree: int,
    octave: int = 4,
    mode: str = "major",
) -> ChordSpec:
    """Return the diatonic triad on a 1-based scale degree of a key."""
    if not 1 <= degree <= 7:
        raise ValueError(f"scale degree must be 1..7, got {degree}")
    normalized = normalize_mode(mode)
    root_pc = (tonic_pc + MODE_STEPS[normalized][degree - 1]) % 12
    quality = MODE_QUALITIES[normalized][degree - 1]
    return ChordSpec(root_pc=root_pc, quality=quality, symbol=chord_symbol(root_pc, quality))


def diatonic_triads(tonic_pc: int, mode: str = "major") -> tuple[ChordSpec, ...]:
    """All seven diatonic triads of a key, in degree order."""
    return tuple(diatonic_chord(tonic_pc, degree, mode=mode) for degree in range(1, 8))


def diatonic_seventh(
    tonic_pc: int,
    degree: int,
    mode: str = "major",
) -> ChordSpec | None:
    """Return the diatonic seventh chord on a degree, or ``None`` if unsupported.

    Harmonic minor's III+ and vii°7 are intentionally outside the supported
    quality set; callers fall back to the triad for those degrees.
    """
    if not 1 <= degree <= 7:
        raise ValueError(f"scale degree must be 1..7, got {degree}")
    normalized = normalize_mode(mode)
    quality = MODE_SEVENTH_QUALITIES[normalized][degree - 1]
    if quality is None:
        return None
    root_pc = (tonic_pc + MODE_STEPS[normalized][degree - 1]) % 12
    return ChordSpec(
        root_pc=root_pc,
        quality=quality,
        symbol=chord_symbol(root_pc, quality),
    )


def diatonic_sevenths(
    tonic_pc: int,
    mode: str = "major",
) -> tuple[ChordSpec | None, ...]:
    """All seven diatonic seventh-chord slots, ``None`` where unsupported."""
    return tuple(diatonic_seventh(tonic_pc, degree, mode=mode) for degree in range(1, 8))


def scale_pitch_classes(tonic_pc: int, mode: str = "major") -> tuple[int, ...]:
    """Return the seven pitch classes of a key."""
    if not 0 <= tonic_pc <= 11:
        raise ValueError(f"tonic_pc must be 0..11, got {tonic_pc}")
    return tuple((tonic_pc + step) % 12 for step in scale_steps(mode))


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


def key_fifths(tonic_pc: int, mode: str = "major") -> int:
    """Return the MusicXML ``fifths`` value for a key (-7..7, practical -5..6)."""
    if not 0 <= tonic_pc <= 11:
        raise ValueError(f"tonic_pc must be 0..11, got {tonic_pc}")
    normalized = normalize_mode(mode)
    raw = (7 * tonic_pc) % 12 if normalized == "major" else ((tonic_pc - 9) * 7) % 12
    return raw if raw <= 6 else raw - 12


def major_scale_pitch_classes(tonic_pc: int) -> tuple[int, ...]:
    """Return the seven pitch classes of a major key."""
    if not 0 <= tonic_pc <= 11:
        raise ValueError(f"tonic_pc must be 0..11, got {tonic_pc}")
    return tuple((tonic_pc + step) % 12 for step in MAJOR_SCALE_STEPS)
