"""Public tempo-map arithmetic: beats, seconds and MIDI ticks.

The music engine stores absolute beat positions (:class:`TempoMark`), but MIDI
needs ticks and wall-clock seconds.  Both conversions live here so the writer
never has to touch library internals.  All functions are pure and unit-tested;
``SongScore.beat_to_seconds`` delegates to the same rules.

Duplicate tempo events at the same beat are resolved deterministically: the
later declaration wins, and a warning is recorded instead of silently dropping
data.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from backend.models.song_score import EPS, TempoMark

MICROSECONDS_PER_MINUTE = 60_000_000


@dataclass(frozen=True)
class TempoSegment:
    """One constant-tempo span ``[start_beat, end_beat)``."""

    start_beat: float
    end_beat: float
    bpm: float


@dataclass(frozen=True)
class TempoMap:
    """Normalized tempo map used for all time conversions.

    Invariants: at least one mark, first mark at beat 0, strictly increasing
    beats, positive BPM.
    """

    marks: tuple[TempoMark, ...]
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_marks(cls, marks: Iterable[TempoMark], *, label: str = "tempo_map") -> TempoMap:
        ordered = sorted(marks, key=lambda mark: mark.beat)
        if not ordered:
            raise ValueError(f"{label} must contain at least one tempo mark")
        if abs(ordered[0].beat) > EPS:
            raise ValueError(f"{label} must start at beat 0, got {ordered[0].beat}")
        for mark in ordered:
            if mark.bpm <= 0:
                raise ValueError(f"{label} has a non-positive BPM: {mark.bpm}")

        normalized: list[TempoMark] = []
        warnings: list[str] = []
        for mark in ordered:
            mark = TempoMark(beat=float(mark.beat), bpm=float(mark.bpm))
            if normalized and abs(mark.beat - normalized[-1].beat) <= EPS:
                warnings.append(
                    f"{label}: duplicate tempo event at beat {mark.beat:g}; "
                    f"the later event ({mark.bpm:g} BPM) wins"
                )
                normalized[-1] = mark
                continue
            normalized.append(mark)
        return cls(marks=tuple(normalized), warnings=tuple(warnings))

    # ---------------------------------------------------------------- queries
    def bpm_at(self, beat: float) -> float:
        """Tempo in force at ``beat`` (the last event at or before it)."""
        bpm = self.marks[0].bpm
        for mark in self.marks:
            if mark.beat > beat + EPS:
                break
            bpm = mark.bpm
        return bpm

    def segments(self, total_beats: float) -> tuple[TempoSegment, ...]:
        """Split ``[0, total_beats]`` into constant-tempo spans."""
        if total_beats < 0:
            raise ValueError(f"total_beats must be >= 0, got {total_beats}")
        result: list[TempoSegment] = []
        for index, mark in enumerate(self.marks):
            start = mark.beat
            if start > total_beats + EPS:
                break
            end = (
                self.marks[index + 1].beat
                if index + 1 < len(self.marks)
                else total_beats
            )
            end = min(end, total_beats)
            if end > start + EPS:
                result.append(TempoSegment(start, end, mark.bpm))
        return tuple(result)

    # ------------------------------------------------------------ conversions
    def beat_to_seconds(self, beat: float) -> float:
        if beat < 0:
            raise ValueError(f"beat must be >= 0, got {beat}")
        seconds = 0.0
        previous_beat = 0.0
        bpm = self.marks[0].bpm
        for mark in self.marks:
            if mark.beat >= beat - EPS:
                break
            seconds += (mark.beat - previous_beat) * 60.0 / bpm
            previous_beat = mark.beat
            bpm = mark.bpm
        return seconds + (beat - previous_beat) * 60.0 / bpm

    def seconds_to_beat(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError(f"seconds must be >= 0, got {seconds}")
        remaining = seconds
        previous_beat = 0.0
        bpm = self.marks[0].bpm
        for mark in self.marks[1:]:
            span = (mark.beat - previous_beat) * 60.0 / bpm
            if remaining <= span:
                return previous_beat + remaining * bpm / 60.0
            remaining -= span
            previous_beat = mark.beat
            bpm = mark.bpm
        return previous_beat + remaining * bpm / 60.0

    def beat_to_tick(self, beat: float, ppq: int) -> int:
        return beat_to_tick(beat, ppq)

    def tick_to_beat(self, tick: int, ppq: int) -> float:
        return tick_to_beat(tick, ppq)


def beat_to_tick(beat: float, ppq: int) -> int:
    """Nearest MIDI tick for an absolute beat position."""
    if ppq <= 0:
        raise ValueError(f"ppq must be > 0, got {ppq}")
    return round(beat * ppq)


def tick_to_beat(tick: int, ppq: int) -> float:
    """Absolute beat position for a MIDI tick."""
    if ppq <= 0:
        raise ValueError(f"ppq must be > 0, got {ppq}")
    return tick / ppq


def tempo_to_microseconds(bpm: float) -> int:
    """MIDI ``set_tempo`` value: microseconds per quarter note."""
    if bpm <= 0:
        raise ValueError(f"bpm must be > 0, got {bpm}")
    return round(MICROSECONDS_PER_MINUTE / bpm)
