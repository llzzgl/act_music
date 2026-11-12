"""Unified music data model for the AI Piano Accompaniment project.

Conventions (AGENTS.md chapter 4.2) — every module must follow them:

* ``pitch``        MIDI note number in ``0..127`` (C4 = 60).
* ``start_beat``   absolute quarter-note position measured from the song start.
* ``duration``     length in quarter notes.
* measure numbers start at 1.
* ``Section.start_bar`` / ``Section.end_bar`` are inclusive.
* ``MusicNote.voice`` is ``0`` for the right hand and ``1`` for the left hand,
  which is also how arrangement tracks are separated.
* tempo is expressed both as a single ``tempo`` (BPM) and as a ``tempo_map``
  so that tempo changes can be added later without breaking the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Sequence

EPS = 1e-6

VOICE_RIGHT = 0
VOICE_LEFT = 1

QUALITY_SYMBOLS: dict[str, str] = {
    "maj": "",
    "min": "m",
    "dim": "dim",
    "aug": "aug",
    "dom7": "7",
    "maj7": "maj7",
    "min7": "m7",
}


class Hand(str, Enum):
    """Arrangement hand; the value doubles as the human readable track name."""

    RIGHT = "right"
    LEFT = "left"

    @property
    def voice(self) -> int:
        return VOICE_RIGHT if self is Hand.RIGHT else VOICE_LEFT


@dataclass(frozen=True)
class MusicNote:
    """A single sounding note.

    Notes are immutable on purpose: the same object is referenced from the
    measure view and from the track view, so neither can silently mutate the
    other.
    """

    pitch: int
    start_beat: float
    duration: float
    velocity: int = 80
    voice: int = VOICE_RIGHT

    def __post_init__(self) -> None:
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        if not 0 <= int(self.pitch) <= 127:
            raise ValueError(f"pitch must be a MIDI note 0..127, got {self.pitch!r}")
        if self.start_beat < -EPS:
            raise ValueError(f"start_beat must be >= 0, got {self.start_beat}")
        if self.duration <= EPS:
            raise ValueError(f"duration must be > 0, got {self.duration}")
        if not 1 <= int(self.velocity) <= 127:
            raise ValueError(f"velocity must be 1..127, got {self.velocity!r}")
        if int(self.voice) not in (VOICE_RIGHT, VOICE_LEFT):
            raise ValueError(f"voice must be 0 (right) or 1 (left), got {self.voice!r}")
        object.__setattr__(self, "pitch", int(self.pitch))
        object.__setattr__(self, "velocity", int(self.velocity))
        object.__setattr__(self, "voice", int(self.voice))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration

    @property
    def hand(self) -> Hand:
        return Hand.RIGHT if self.voice == VOICE_RIGHT else Hand.LEFT


@dataclass(frozen=True)
class Chord:
    """A chord placed at an absolute beat position.

    ``root_pc`` is a pitch class ``0..11``; ``quality`` is a key of
    :data:`QUALITY_SYMBOLS`; ``symbol`` is the display name (e.g. ``"Am"``).
    """

    symbol: str
    root_pc: int
    quality: str
    start_beat: float
    duration: float
    bass_pc: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        if not 0 <= int(self.root_pc) <= 11:
            raise ValueError(f"root_pc must be 0..11, got {self.root_pc!r}")
        if self.quality not in QUALITY_SYMBOLS:
            raise ValueError(
                f"unsupported chord quality {self.quality!r}; "
                f"expected one of {sorted(QUALITY_SYMBOLS)}"
            )
        if self.start_beat < -EPS:
            raise ValueError(f"chord start_beat must be >= 0, got {self.start_beat}")
        if self.duration <= EPS:
            raise ValueError(f"chord duration must be > 0, got {self.duration}")
        if self.bass_pc is not None and not 0 <= int(self.bass_pc) <= 11:
            raise ValueError(f"bass_pc must be 0..11, got {self.bass_pc!r}")

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration


@dataclass(frozen=True)
class Measure:
    """Structural view of one bar plus the notes that start inside it."""

    measure_number: int
    start_beat: float
    duration: float
    notes: tuple[MusicNote, ...] = ()

    def __post_init__(self) -> None:
        if self.measure_number < 1:
            raise ValueError(f"measure_number starts at 1, got {self.measure_number}")


@dataclass(frozen=True)
class Section:
    """A named span of bars with inclusive bounds."""

    name: str
    start_bar: int
    end_bar: int

    def __post_init__(self) -> None:
        if self.start_bar < 1:
            raise ValueError(f"section start_bar starts at 1, got {self.start_bar}")
        if self.end_bar < self.start_bar:
            raise ValueError(
                f"section {self.name!r}: end_bar ({self.end_bar}) "
                f"< start_bar ({self.start_bar})"
            )


@dataclass(frozen=True)
class TempoMark:
    beat: float
    bpm: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "beat", float(self.beat))
        object.__setattr__(self, "bpm", float(self.bpm))
        if self.beat < -EPS:
            raise ValueError(f"tempo mark beat must be >= 0, got {self.beat}")
        if self.bpm <= 0:
            raise ValueError(f"bpm must be > 0, got {self.bpm}")


@dataclass(frozen=True)
class TimeSignature:
    numerator: int
    denominator: int

    def __post_init__(self) -> None:
        if self.numerator <= 0:
            raise ValueError(f"time signature numerator must be > 0, got {self.numerator}")
        if self.denominator not in (1, 2, 4, 8, 16):
            raise ValueError(
                f"time signature denominator must be a power of two, "
                f"got {self.denominator}"
            )

    @property
    def bar_beats(self) -> float:
        """Bar length in quarter notes (4/4 -> 4.0, 6/8 -> 3.0)."""
        return self.numerator * (4.0 / self.denominator)

    def __str__(self) -> str:
        return f"{self.numerator}/{self.denominator}"


@dataclass(frozen=True)
class Track:
    """One MIDI track / voice (right hand or left hand for this PoC)."""

    index: int
    name: str
    program: int
    hand: Hand
    notes: tuple[MusicNote, ...] = ()

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError(f"track index must be >= 0, got {self.index}")
        if not 0 <= int(self.program) <= 127:
            raise ValueError(f"program must be 0..127, got {self.program!r}")
        for note in self.notes:
            if note.voice != self.hand.voice:
                raise ValueError(
                    f"track {self.name!r} ({self.hand.value}) contains a note "
                    f"with voice {note.voice}"
                )


@dataclass(frozen=True)
class ArrangementConfig:
    """Parameters that control the rule-based arrangement."""

    pattern: str
    intro_bars: int = 4
    body_bars: int = 8
    outro_bars: int = 4
    right_hand_octave: int = 4
    left_hand_octave: int = 3
    final_bass_octave: int = 2
    velocity: int = 80
    program: int = 0  # General MIDI acoustic grand piano

    def __post_init__(self) -> None:
        if self.pattern not in ("block", "arpeggio", "bass_chord"):
            raise ValueError(
                f"unsupported pattern {self.pattern!r}; "
                "expected block, arpeggio or bass_chord"
            )
        for name in ("intro_bars", "body_bars", "outro_bars"):
            value = getattr(self, name)
            if value < 0:
                raise ValueError(f"{name} must be >= 0, got {value}")
        if self.intro_bars + self.body_bars + self.outro_bars == 0:
            raise ValueError("the arrangement must contain at least one bar")
        if not 1 <= self.velocity <= 127:
            raise ValueError(f"velocity must be 1..127, got {self.velocity}")


@dataclass
class SongScore:
    """The single shared representation of a song arrangement.

    ``measures`` is a structural view built from the same immutable
    :class:`MusicNote` objects stored in ``tracks``; :meth:`validate` proves the
    two views agree.
    """

    song_id: str
    title: str
    key: str
    tempo: float
    time_signature: TimeSignature
    tempo_map: tuple[TempoMark, ...]
    measures: tuple[Measure, ...]
    sections: tuple[Section, ...]
    chords: tuple[Chord, ...]
    tracks: tuple[Track, ...]
    arrangement: ArrangementConfig
    metadata: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ shape
    @property
    def total_bars(self) -> int:
        return len(self.measures)

    @property
    def total_beats(self) -> float:
        return self.measures[-1].start_beat + self.measures[-1].duration if self.measures else 0.0

    @property
    def notes(self) -> list[MusicNote]:
        return [note for track in self.tracks for note in track.notes]

    @property
    def bar_beats(self) -> float:
        return self.time_signature.bar_beats

    # ------------------------------------------------------------------- time
    def beat_to_seconds(self, beat: float) -> float:
        """Convert an absolute beat position to seconds using the tempo map."""
        if not self.tempo_map:
            return beat * 60.0 / self.tempo
        seconds = 0.0
        previous_beat = 0.0
        bpm = self.tempo_map[0].bpm
        for mark in self.tempo_map:
            if mark.beat >= beat - EPS:
                break
            seconds += (mark.beat - previous_beat) * 60.0 / bpm
            previous_beat = mark.beat
            bpm = mark.bpm
        return seconds + (beat - previous_beat) * 60.0 / bpm

    @property
    def duration_seconds(self) -> float:
        return self.beat_to_seconds(self.total_beats)

    # -------------------------------------------------------------- validation
    def validate(self) -> None:
        """Raise ``ValueError`` when the score violates the shared conventions."""
        if self.tempo <= 0:
            raise ValueError(f"tempo must be > 0, got {self.tempo}")
        if not self.tempo_map:
            raise ValueError("tempo_map must contain at least one mark")
        if abs(self.tempo_map[0].beat) > EPS:
            raise ValueError("the first tempo mark must sit on beat 0")
        if abs(self.tempo_map[0].bpm - self.tempo) > EPS:
            raise ValueError(
                f"tempo ({self.tempo}) and tempo_map[0].bpm "
                f"({self.tempo_map[0].bpm}) disagree"
            )
        beats = [mark.beat for mark in self.tempo_map]
        if any(b <= a for a, b in zip(beats, beats[1:])):
            raise ValueError("tempo_map must be strictly increasing")

        if not self.measures:
            raise ValueError("a score must contain at least one measure")

        bar = self.bar_beats
        for index, measure in enumerate(self.measures):
            expected_number = index + 1
            if measure.measure_number != expected_number:
                raise ValueError(
                    f"measure numbering must be contiguous from 1: expected "
                    f"{expected_number}, got {measure.measure_number}"
                )
            expected_start = index * bar
            if abs(measure.start_beat - expected_start) > EPS:
                raise ValueError(
                    f"measure {measure.measure_number}: start_beat "
                    f"{measure.start_beat} != {expected_start}"
                )
            if abs(measure.duration - bar) > EPS:
                raise ValueError(
                    f"measure {measure.measure_number}: duration "
                    f"{measure.duration} != bar length {bar}"
                )

        if self.sections:
            cursor = 1
            for section in self.sections:
                if section.start_bar != cursor:
                    raise ValueError(
                        f"sections must cover the song without gaps; "
                        f"{section.name!r} starts at bar {section.start_bar}, "
                        f"expected {cursor}"
                    )
                cursor = section.end_bar + 1
            if cursor != self.total_bars + 1:
                raise ValueError(
                    f"sections cover bars 1..{cursor - 1}, "
                    f"but the song has {self.total_bars} bars"
                )

        measure_notes: list[MusicNote] = [note for m in self.measures for note in m.notes]
        track_notes: list[MusicNote] = [note for t in self.tracks for note in t.notes]
        key = lambda n: (n.voice, n.pitch, round(n.start_beat, 6), round(n.duration, 6))
        if sorted(map(key, measure_notes)) != sorted(map(key, track_notes)):
            raise ValueError("measures and tracks do not describe the same notes")

        seen_voices = {track.hand.voice for track in self.tracks}
        if len(seen_voices) != len(self.tracks):
            raise ValueError("tracks must use distinct voices")

        for track in self.tracks:
            ordered = sorted(track.notes, key=lambda n: (n.start_beat, n.pitch))
            by_pitch: dict[int, list[MusicNote]] = {}
            for note in ordered:
                by_pitch.setdefault(note.pitch, []).append(note)
            for pitch_notes in by_pitch.values():
                for first, second in zip(pitch_notes, pitch_notes[1:]):
                    if second.start_beat < first.end_beat - EPS:
                        raise ValueError(
                            f"track {track.name!r}: pitch {first.pitch} is "
                            f"retriggered at beat {second.start_beat} before the "
                            f"previous note ends at {first.end_beat}"
                        )

        total_beats = self.total_beats
        for chord in self.chords:
            if chord.end_beat > total_beats + EPS:
                raise ValueError(
                    f"chord {chord.symbol!r} ends at beat {chord.end_beat}, "
                    f"past the song end ({total_beats})"
                )


@dataclass(frozen=True)
class ScoreBuildResult:
    """Convenience bundle returned by the PoC pipeline."""

    score: SongScore
    midi_path: str
    wav_path: str | None = None


def notes_by_measure(
    notes: Iterable[MusicNote], bar_beats: float, total_bars: int
) -> tuple[Measure, ...]:
    """Group notes into bar views following the absolute-beat convention."""
    buckets: list[list[MusicNote]] = [[] for _ in range(total_bars)]
    for note in notes:
        index = int(note.start_beat // bar_beats)
        if index >= total_bars:
            raise ValueError(
                f"note at beat {note.start_beat} falls outside the "
                f"{total_bars} bars of the arrangement"
            )
        if note.end_beat > (index + 1) * bar_beats + EPS:
            raise ValueError(
                f"note at beat {note.start_beat} crosses the bar line at beat "
                f"{(index + 1) * bar_beats}"
            )
        buckets[index].append(note)
    return tuple(
        Measure(
            measure_number=index + 1,
            start_beat=index * bar_beats,
            duration=bar_beats,
            notes=tuple(sorted(bucket, key=lambda n: (n.start_beat, n.pitch))),
        )
        for index, bucket in enumerate(buckets)
    )


def parse_progression(progression: Sequence[str]) -> tuple[str, ...]:
    """Normalize a progression into a tuple of chord symbols."""
    cleaned = tuple(symbol.strip() for symbol in progression if symbol and symbol.strip())
    if not cleaned:
        raise ValueError("progression must contain at least one chord")
    return cleaned
