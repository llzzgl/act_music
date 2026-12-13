"""Unified music data model for the AI Piano Accompaniment project.

The model was redesigned in phase 2 around a **single absolute timeline**
(AGENTS.md chapter 4.2, docs/data-model.md):

* ``pitch``        MIDI note number in ``0..127`` (C4 = 60).
* ``start_beat``   absolute quarter-note position measured from the song start.
* ``duration``     length in quarter notes; a note may cross bar lines.
* ``measure_number`` is the **internal** 1-based index of a bar in this score.
* ``source_measure_number`` is the number printed in the original MusicXML and
  may differ from the internal index (pickup bars, repeats, unusual numbering).
* ``part_id`` / ``staff_id`` / ``voice_id`` keep the source score structure.
* ``voice`` (0 = right hand, 1 = left hand) is the performance channel used by
  the arranger and the MIDI writer; ``voice_id`` is the notated voice.
* ``tie`` records MusicXML tie state; :meth:`SongScore.performance_notes`
  merges tied chains into the single sounding note MIDI should contain.
* tempo, key and time signature are stored as events so changes inside a song
  are preserved without touching the note timeline.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from itertools import pairwise
from typing import Any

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
    "m7b5": "m7b5",
    "sus2": "sus2",
    "sus4": "sus4",
}

KEY_MODES: tuple[str, ...] = ("major", "minor")


class Hand(str, Enum):
    """Arrangement hand; the value doubles as the human readable track name."""

    RIGHT = "right"
    LEFT = "left"

    @property
    def voice(self) -> int:
        return VOICE_RIGHT if self is Hand.RIGHT else VOICE_LEFT


class TieState(str, Enum):
    """MusicXML tie state of a notated note."""

    NONE = "none"
    START = "start"
    CONTINUE = "continue"
    STOP = "stop"

    @classmethod
    def parse(cls, value: TieState | str | None) -> TieState:
        if value is None:
            return cls.NONE
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().lower())
        except ValueError as exc:
            raise ValueError(
                f"unknown tie state {value!r}; expected one of "
                f"{[member.value for member in cls]}"
            ) from exc


@dataclass(frozen=True)
class MusicNote:
    """A single sounding note on the absolute timeline.

    Notes are immutable on purpose: the same object is referenced from the
    measure view, the global note list and the performance tracks, so no view
    can silently mutate another one.
    """

    pitch: int
    start_beat: float
    duration: float
    velocity: int = 80
    voice: int = VOICE_RIGHT
    part_id: str = "P1"
    staff_id: int = 1
    voice_id: int = 1
    tie: TieState = TieState.NONE
    role: str = "unknown"
    source: str = "score"
    fermata: bool = False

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
        if not str(self.part_id):
            raise ValueError("part_id must be a non-empty string")
        if int(self.staff_id) < 1:
            raise ValueError(f"staff_id starts at 1, got {self.staff_id!r}")
        if int(self.voice_id) < 1:
            raise ValueError(f"voice_id starts at 1, got {self.voice_id!r}")
        role = str(self.role or "unknown").strip()
        source = str(self.source or "score").strip()
        if not role:
            raise ValueError("role must be a non-empty string")
        if not source:
            raise ValueError("source must be a non-empty string")
        object.__setattr__(self, "pitch", int(self.pitch))
        object.__setattr__(self, "velocity", int(self.velocity))
        object.__setattr__(self, "voice", int(self.voice))
        object.__setattr__(self, "staff_id", int(self.staff_id))
        object.__setattr__(self, "voice_id", int(self.voice_id))
        object.__setattr__(self, "tie", TieState.parse(self.tie))
        object.__setattr__(self, "role", role)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "fermata", bool(self.fermata))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration

    @property
    def hand(self) -> Hand:
        return Hand.RIGHT if self.voice == VOICE_RIGHT else Hand.LEFT


@dataclass(frozen=True)
class Rest:
    """A notated rest; kept so the parsed score stays a complete transcription."""

    start_beat: float
    duration: float
    part_id: str = "P1"
    staff_id: int = 1
    voice_id: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        if self.start_beat < -EPS:
            raise ValueError(f"rest start_beat must be >= 0, got {self.start_beat}")
        if self.duration <= EPS:
            raise ValueError(f"rest duration must be > 0, got {self.duration}")
        if not str(self.part_id):
            raise ValueError("rest part_id must be a non-empty string")
        if int(self.staff_id) < 1:
            raise ValueError(f"rest staff_id starts at 1, got {self.staff_id!r}")
        if int(self.voice_id) < 1:
            raise ValueError(f"rest voice_id starts at 1, got {self.voice_id!r}")
        object.__setattr__(self, "staff_id", int(self.staff_id))
        object.__setattr__(self, "voice_id", int(self.voice_id))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration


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
class Part:
    """A notated part, e.g. the piano part with two staves."""

    part_id: str
    name: str
    staff_ids: tuple[int, ...] = (1,)

    def __post_init__(self) -> None:
        if not self.part_id:
            raise ValueError("part_id must be a non-empty string")
        if not self.name:
            raise ValueError("part name must be a non-empty string")
        if not self.staff_ids:
            raise ValueError("a part must contain at least one staff")
        if any(staff < 1 for staff in self.staff_ids):
            raise ValueError(f"staff ids start at 1, got {self.staff_ids!r}")


@dataclass(frozen=True)
class Measure:
    """Structural view of one bar plus the notes that *start* inside it.

    Notes may extend past ``start_beat + duration``; a bar is a window on the
    timeline, not a container. ``duration`` comes from the source score, so a
    pickup bar can be shorter than the time signature.
    """

    measure_number: int
    start_beat: float
    duration: float
    notes: tuple[MusicNote, ...] = ()
    source_measure_number: int | None = None
    time_signature: TimeSignature | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        if self.measure_number < 1:
            raise ValueError(f"measure_number starts at 1, got {self.measure_number}")
        if self.start_beat < -EPS:
            raise ValueError(f"measure start_beat must be >= 0, got {self.start_beat}")
        if self.duration <= EPS:
            raise ValueError(f"measure duration must be > 0, got {self.duration}")

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration


@dataclass(frozen=True)
class Section:
    """A named span of bars with inclusive bounds (internal bar numbers)."""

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
class KeySignatureEvent:
    """A key signature that starts at ``beat``.

    ``tonic`` is a pitch class, ``mode`` is ``"major"`` or ``"minor"`` and
    ``fifths`` keeps the original MusicXML spelling (-7..7).
    """

    beat: float
    tonic: int
    mode: str
    fifths: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "beat", float(self.beat))
        if self.beat < -EPS:
            raise ValueError(f"key signature beat must be >= 0, got {self.beat}")
        if not 0 <= int(self.tonic) <= 11:
            raise ValueError(f"key tonic must be a pitch class 0..11, got {self.tonic!r}")
        if self.mode not in KEY_MODES:
            raise ValueError(f"key mode must be one of {KEY_MODES}, got {self.mode!r}")
        if not -7 <= int(self.fifths) <= 7:
            raise ValueError(f"key fifths must be -7..7, got {self.fifths!r}")
        object.__setattr__(self, "tonic", int(self.tonic))
        object.__setattr__(self, "fifths", int(self.fifths))


@dataclass(frozen=True)
class TimeSignatureEvent:
    """A time signature change at ``beat``."""

    beat: float
    time_signature: TimeSignature

    def __post_init__(self) -> None:
        object.__setattr__(self, "beat", float(self.beat))
        if self.beat < -EPS:
            raise ValueError(f"time signature beat must be >= 0, got {self.beat}")


@dataclass(frozen=True)
class ControlChange:
    """A MIDI controller event on a track (currently sustain pedal, CC64)."""

    beat: float
    controller: int
    value: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "beat", float(self.beat))
        object.__setattr__(self, "controller", int(self.controller))
        object.__setattr__(self, "value", int(self.value))
        if self.beat < -EPS:
            raise ValueError(f"control change beat must be >= 0, got {self.beat}")
        if not 0 <= self.controller <= 127:
            raise ValueError(f"controller must be 0..127, got {self.controller}")
        if not 0 <= self.value <= 127:
            raise ValueError(f"controller value must be 0..127, got {self.value}")


@dataclass(frozen=True)
class Track:
    """One MIDI track / voice (right hand or left hand for this PoC)."""

    index: int
    name: str
    program: int
    hand: Hand
    notes: tuple[MusicNote, ...] = ()
    control_changes: tuple[ControlChange, ...] = ()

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
    interlude_bars: int = 0
    outro_bars: int = 4
    right_hand_octave: int = 4
    left_hand_octave: int = 3
    final_bass_octave: int = 2
    velocity: int = 80
    program: int = 0  # General MIDI acoustic grand piano
    expression: bool = True
    melody_mode: str = "throughout"  # "throughout" or "guide" (texture only)
    emotion: str = "neutral"

    def __post_init__(self) -> None:
        # "none" marks a parsed source score that has not been arranged yet.
        if self.pattern not in ("block", "arpeggio", "bass_chord", "texture", "none"):
            raise ValueError(
                f"unsupported pattern {self.pattern!r}; "
                "expected block, arpeggio, bass_chord, texture or none"
            )
        if self.melody_mode not in ("throughout", "guide"):
            raise ValueError(
                f"melody_mode must be 'throughout' or 'guide', got {self.melody_mode!r}"
            )
        if self.emotion not in ("neutral", "passionate", "solemn", "reverent", "joyful"):
            raise ValueError(
                "emotion must be neutral, passionate, solemn, reverent or joyful, "
                f"got {self.emotion!r}"
            )
        for name in ("intro_bars", "body_bars", "interlude_bars", "outro_bars"):
            value = getattr(self, name)
            if value < 0:
                raise ValueError(f"{name} must be >= 0, got {value}")
        if self.intro_bars + self.body_bars + self.outro_bars == 0:
            raise ValueError("the arrangement must contain at least one bar")
        if not 1 <= self.velocity <= 127:
            raise ValueError(f"velocity must be 1..127, got {self.velocity}")


@dataclass
class SongScore:
    """The single shared representation of a song.

    ``notes`` is the authoritative absolute-timeline note list for parsed
    scores. ``tracks`` holds the generated performance split by hand, and
    ``measures`` is a windowed view built from the same immutable note objects.
    :meth:`validate` proves the views agree.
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
    notes: tuple[MusicNote, ...] = ()
    rests: tuple[Rest, ...] = ()
    parts: tuple[Part, ...] = ()
    key_signature_events: tuple[KeySignatureEvent, ...] = ()
    time_signature_events: tuple[TimeSignatureEvent, ...] = ()
    #: What the score physically writes (e.g. ``"C major"`` / ``"A minor"``).
    key_signature: str | None = None
    #: The key the music actually centres on; equals ``key_signature`` until an
    #: analysis module (or the user) decides otherwise.
    tonal_center: str | None = None

    # ------------------------------------------------------------------ shape
    @property
    def total_bars(self) -> int:
        return len(self.measures)

    @property
    def total_beats(self) -> float:
        if not self.measures:
            return 0.0
        return self.measures[-1].start_beat + self.measures[-1].duration

    @property
    def all_notes(self) -> list[MusicNote]:
        """Every sounding note: the parsed timeline if present, else the tracks."""
        if self.notes:
            return list(self.notes)
        return [note for track in self.tracks for note in track.notes]

    @property
    def bar_beats(self) -> float:
        return self.time_signature.bar_beats

    @property
    def key_event(self) -> KeySignatureEvent | None:
        return self.key_signature_events[0] if self.key_signature_events else None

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

    def seconds_to_beat(self, seconds: float) -> float:
        """Convert wall-clock seconds back to an absolute beat position."""
        if seconds < 0:
            raise ValueError(f"seconds must be >= 0, got {seconds}")
        if not self.tempo_map:
            return seconds * self.tempo / 60.0
        remaining = seconds
        previous_beat = 0.0
        bpm = self.tempo_map[0].bpm
        for mark in self.tempo_map[1:]:
            span = (mark.beat - previous_beat) * 60.0 / bpm
            if remaining <= span:
                return previous_beat + remaining * bpm / 60.0
            remaining -= span
            previous_beat = mark.beat
            bpm = mark.bpm
        return previous_beat + remaining * bpm / 60.0

    def timeline(self):
        """Return the authoritative bar/beat/second timeline."""
        from backend.music.timeline import ScoreTimeline

        return ScoreTimeline.from_score(self)

    def bar_to_beat(self, bar: int, beat_in_bar: float = 0.0) -> float:
        return self.timeline().bar_to_beat(bar, beat_in_bar)

    def beat_to_bar(self, beat: float) -> tuple[int, float]:
        return self.timeline().beat_to_bar(beat)

    def seconds_to_bar(self, seconds: float) -> tuple[int, float]:
        return self.timeline().seconds_to_bar(seconds)

    @property
    def duration_seconds(self) -> float:
        return self.beat_to_seconds(self.total_beats)

    # ------------------------------------------------------------------- ties
    def performance_notes(self, warnings: list[str] | None = None) -> tuple[MusicNote, ...]:
        """Merge tied notes into one sounding note per chain.

        A chain is matched by part/staff/voice/pitch and by adjacent
        ``start_beat`` values. Ties that do not match stay as separate notes so
        that parsing never silently drops data; when ``warnings`` is provided,
        every unmatched start/stop is recorded there.
        """
        ordered = sorted(
            self.all_notes,
            key=lambda note: (note.part_id, note.staff_id, note.voice_id, note.pitch, note.start_beat),
        )
        result: list[MusicNote] = []
        open_by_key: dict[tuple[str, int, int, int], MusicNote] = {}
        for note in ordered:
            key = (note.part_id, note.staff_id, note.voice_id, note.pitch)
            current = open_by_key.get(key)
            if (
                current is not None
                and note.tie in (TieState.CONTINUE, TieState.STOP)
                and abs(note.start_beat - current.end_beat) <= EPS
            ):
                merged = replace(
                    current,
                    duration=note.end_beat - current.start_beat,
                    tie=TieState.NONE if note.tie is TieState.STOP else TieState.CONTINUE,
                )
                if note.tie is TieState.STOP:
                    result.append(merged)
                    del open_by_key[key]
                else:
                    open_by_key[key] = merged
                continue
            if current is not None:
                result.append(current)
                del open_by_key[key]
            if note.tie in (TieState.START, TieState.CONTINUE):
                open_by_key[key] = note
            else:
                result.append(note)
        result.extend(open_by_key.values())
        merged = tuple(sorted(result, key=lambda note: (note.start_beat, note.pitch, note.voice)))
        if warnings is not None:
            for note in merged:
                if note.tie in (TieState.START, TieState.CONTINUE):
                    warnings.append(
                        f"tie start on pitch {note.pitch} at beat {note.start_beat:g} "
                        "has no matching continuation"
                    )
                elif note.tie is TieState.STOP:
                    warnings.append(
                        f"tie stop on pitch {note.pitch} at beat {note.start_beat:g} "
                        "has no matching start"
                    )
        return merged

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
        if any(b <= a for a, b in pairwise(beats)):
            raise ValueError("tempo_map must be strictly increasing")

        if not self.measures:
            raise ValueError("a score must contain at least one measure")

        for index, measure in enumerate(self.measures):
            expected_number = index + 1
            if measure.measure_number != expected_number:
                raise ValueError(
                    f"measure numbering must be contiguous from 1: expected "
                    f"{expected_number}, got {measure.measure_number}"
                )
            if index:
                previous = self.measures[index - 1]
                if abs(measure.start_beat - previous.end_beat) > EPS:
                    raise ValueError(
                        f"measure {measure.measure_number}: start_beat "
                        f"{measure.start_beat} does not follow measure "
                        f"{previous.measure_number} at {previous.end_beat}"
                    )
            if measure.time_signature is not None:
                bar = measure.time_signature.bar_beats
                if measure.duration > bar + EPS:
                    raise ValueError(
                        f"measure {measure.measure_number}: duration "
                        f"{measure.duration} exceeds its time signature {measure.time_signature}"
                    )
            if measure.source_measure_number is not None and measure.source_measure_number < 0:
                raise ValueError(
                    f"measure {measure.measure_number}: source_measure_number "
                    f"must be >= 0, got {measure.source_measure_number}"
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

        global_notes = self.all_notes
        measure_notes: list[MusicNote] = [note for m in self.measures for note in m.notes]

        def note_key(n: MusicNote) -> tuple[object, ...]:
            return (
                n.voice,
                n.pitch,
                round(n.start_beat, 6),
                round(n.duration, 6),
                n.part_id,
                n.staff_id,
                n.voice_id,
                n.tie.value,
            )

        if sorted(map(note_key, measure_notes)) != sorted(map(note_key, global_notes)):
            raise ValueError("measures and the global note list describe different notes")

        for note in global_notes:
            if note.start_beat >= self.total_beats + EPS:
                raise ValueError(
                    f"note at beat {note.start_beat} starts after the song end "
                    f"({self.total_beats})"
                )

        if self.tracks:
            track_notes: list[MusicNote] = [note for t in self.tracks for note in t.notes]
            if sorted(map(note_key, track_notes)) != sorted(map(note_key, global_notes)):
                raise ValueError("tracks and the global note list describe different notes")
            if len({track.hand.voice for track in self.tracks}) != len(self.tracks):
                raise ValueError("tracks must use distinct voices")
            for track in self.tracks:
                for event in track.control_changes:
                    if event.beat > self.total_beats + EPS:
                        raise ValueError(
                            f"track {track.name!r}: controller {event.controller} "
                            f"event at beat {event.beat} lies past the song end "
                            f"({self.total_beats})"
                        )
                ordered = sorted(track.notes, key=lambda n: (n.start_beat, n.pitch))
                by_pitch: dict[int, list[MusicNote]] = {}
                for note in ordered:
                    by_pitch.setdefault(note.pitch, []).append(note)
                for pitch_notes in by_pitch.values():
                    for first, second in pairwise(pitch_notes):
                        if second.start_beat < first.end_beat - EPS:
                            raise ValueError(
                                f"track {track.name!r}: pitch {first.pitch} is "
                                f"retriggered at beat {second.start_beat} before the "
                                f"previous note ends at {first.end_beat}"
                            )

        total_beats = self.total_beats
        for chord in self.chords:
            if chord.start_beat < -EPS or chord.end_beat > total_beats + EPS:
                raise ValueError(
                    f"chord {chord.symbol!r} spans beat {chord.start_beat}.."
                    f"{chord.end_beat}, outside the song (0..{total_beats})"
                )

        for rest in self.rests:
            if rest.end_beat > total_beats + EPS:
                raise ValueError(
                    f"rest at beat {rest.start_beat} ends at {rest.end_beat}, "
                    f"past the song end ({total_beats})"
                )

        self._validate_events(self.key_signature_events, "key signature")
        self._validate_events(self.time_signature_events, "time signature")
        if self.parts and len({part.part_id for part in self.parts}) != len(self.parts):
            raise ValueError("part ids must be unique")

    def _validate_events(self, events: Sequence[Any], label: str) -> None:
        if not events:
            return
        beats = [event.beat for event in events]
        if abs(beats[0]) > EPS:
            raise ValueError(f"the first {label} event must start at beat 0")
        if any(b <= a for a, b in pairwise(beats)):
            raise ValueError(f"{label} events must be strictly increasing")
        if beats[-1] > self.total_beats + EPS:
            raise ValueError(
                f"{label} event at beat {beats[-1]} lies past the song end "
                f"({self.total_beats})"
            )


@dataclass(frozen=True)
class ScoreBuildResult:
    """Convenience bundle returned by the PoC pipeline."""

    score: SongScore
    midi_path: str
    wav_path: str | None = None


def measure_at_beat(measures: Sequence[Measure], beat: float) -> Measure | None:
    """Return the measure window that contains ``beat`` (start inclusive)."""
    for measure in measures:
        if measure.start_beat - EPS <= beat < measure.end_beat - EPS:
            return measure
    if measures and abs(beat - measures[-1].end_beat) <= EPS:
        return measures[-1]
    return None


def with_measure_notes(
    measures: Sequence[Measure], notes: Iterable[MusicNote]
) -> tuple[Measure, ...]:
    """Attach every note to the measure it starts in (notes may cross bars)."""
    buckets: dict[int, list[MusicNote]] = {measure.measure_number: [] for measure in measures}
    for note in notes:
        measure = measure_at_beat(measures, note.start_beat)
        if measure is None:
            raise ValueError(
                f"note at beat {note.start_beat} does not start inside any measure"
            )
        buckets[measure.measure_number].append(note)
    return tuple(
        replace(
            measure,
            notes=tuple(sorted(buckets[measure.measure_number], key=lambda n: (n.start_beat, n.pitch))),
        )
        for measure in measures
    )


def notes_by_measure(
    notes: Iterable[MusicNote], bar_beats: float, total_bars: int
) -> tuple[Measure, ...]:
    """Group notes into equal-length bar views on the absolute timeline.

    Kept for the phase-1 equal-bar arrangement. Notes that cross a bar line are
    allowed; only their start position decides the bar.
    """
    measures = tuple(
        Measure(measure_number=index + 1, start_beat=index * bar_beats, duration=bar_beats)
        for index in range(total_bars)
    )
    return with_measure_notes(measures, notes)


def parse_progression(progression: Sequence[str]) -> tuple[str, ...]:
    """Normalize a progression into a tuple of chord symbols."""
    cleaned = tuple(symbol.strip() for symbol in progression if symbol and symbol.strip())
    if not cleaned:
        raise ValueError("progression must contain at least one chord")
    return cleaned
