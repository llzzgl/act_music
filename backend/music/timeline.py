"""Authoritative bar/beat/second timeline for a :class:`SongScore`.

The engine stores everything on one absolute beat axis, but bars are *windows*
on that axis (pickup bars and irregular bars are shorter or longer than the
written time signature).  The frontend must not recreate bar arithmetic from a
single ``bar_beats`` value, so this module owns:

* a :class:`BarPosition` for every measure, including pickup/irregular flags;
* ``bar_to_beat`` / ``beat_to_bar`` (the coordinate contract);
* ``beat_to_seconds`` / ``seconds_to_beat`` via the multi-segment tempo map.

All conversions are pure and use the existing :class:`TempoMap` implementation.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.models.song_score import (
    EPS,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
)
from backend.music.tempo_map import TempoMap

if TYPE_CHECKING:  # pragma: no cover - avoids a model/engine import cycle
    from backend.models.song_score import SongScore


@dataclass(frozen=True)
class BarPosition:
    """One bar on the absolute beat timeline."""

    bar: int
    start_beat: float
    duration: float
    time_signature: TimeSignature
    is_pickup: bool = False
    source_measure_number: int | None = None

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration

    @property
    def nominal_beats(self) -> float:
        return self.time_signature.bar_beats

    def as_dict(self) -> dict[str, Any]:
        return {
            "bar": self.bar,
            "start_beat": round(self.start_beat, 6),
            "duration": round(self.duration, 6),
            "end_beat": round(self.end_beat, 6),
            "numerator": self.time_signature.numerator,
            "denominator": self.time_signature.denominator,
            "time_signature": str(self.time_signature),
            "bar_beats": round(self.nominal_beats, 6),
            "is_pickup": self.is_pickup,
        }


@dataclass(frozen=True)
class ScoreTimeline:
    """Bar/beat/second contract shared by API, playback and arrangement."""

    bars: tuple[BarPosition, ...]
    tempo_map: tuple[TempoMark, ...]
    time_signature_events: tuple[TimeSignatureEvent, ...]
    total_beats: float
    duration_seconds: float
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.bars:
            raise ValueError("a timeline must contain at least one bar")
        for index, bar in enumerate(self.bars):
            if bar.bar != index + 1:
                raise ValueError(
                    f"timeline bars must be numbered from 1 without gaps; "
                    f"expected {index + 1}, got {bar.bar}"
                )
            if index and abs(bar.start_beat - self.bars[index - 1].end_beat) > 0.01:
                raise ValueError(
                    f"timeline bar {bar.bar} starts at {bar.start_beat}, "
                    f"but the previous bar ends at {self.bars[index - 1].end_beat}"
                )
        if self.total_beats < 0:
            raise ValueError("total_beats must be >= 0")

    @classmethod
    def from_score(cls, score: SongScore) -> ScoreTimeline:
        """Build the timeline from ``score.measures`` (never from bar_beats)."""
        if not score.measures:
            raise ValueError("cannot build a timeline for a score without measures")

        tempo_marks = score.tempo_map or (TempoMark(0.0, score.tempo),)
        tempo = TempoMap.from_marks(tempo_marks, label="score tempo_map")
        ts_events = tuple(score.time_signature_events) or (
            TimeSignatureEvent(0.0, score.time_signature),
        )

        bars: list[BarPosition] = []
        for index, measure in enumerate(score.measures):
            ts = measure.time_signature or _time_signature_at(
                ts_events, measure.start_beat, default=score.time_signature
            )
            is_pickup = (
                index == 0
                and measure.duration < ts.bar_beats - EPS
                # A final short bar is incomplete, not a pickup.
                and score.total_bars > 1
            )
            bars.append(
                BarPosition(
                    bar=measure.measure_number,
                    start_beat=measure.start_beat,
                    duration=measure.duration,
                    time_signature=ts,
                    is_pickup=is_pickup,
                    source_measure_number=measure.source_measure_number,
                )
            )

        total_beats = bars[-1].end_beat
        duration_seconds = tempo.beat_to_seconds(total_beats)
        return cls(
            bars=tuple(bars),
            tempo_map=tuple(tempo.marks),
            time_signature_events=ts_events,
            total_beats=total_beats,
            duration_seconds=duration_seconds,
            warnings=tempo.warnings,
        )

    # -------------------------------------------------------------- coordinates
    def bar_to_beat(self, bar: int, beat_in_bar: float = 0.0) -> float:
        """Convert ``bar`` (1-based) + offset to an absolute beat."""
        if bar < 1 or bar > len(self.bars):
            raise ValueError(f"bar must be 1..{len(self.bars)}, got {bar}")
        if beat_in_bar < -EPS:
            raise ValueError(f"beat_in_bar must be >= 0, got {beat_in_bar}")
        position = self.bars[bar - 1]
        if beat_in_bar > position.duration + 0.01:
            raise ValueError(
                f"beat_in_bar {beat_in_bar} exceeds bar {bar} duration "
                f"{position.duration}"
            )
        return position.start_beat + beat_in_bar

    def beat_to_bar(self, beat: float) -> tuple[int, float]:
        """Return ``(bar, beat_in_bar)`` for an absolute beat.

        A beat exactly on a barline belongs to the *next* bar.  The end of the
        last bar is returned as ``(last_bar, last_duration)``.
        """
        if beat < -EPS:
            raise ValueError(f"beat must be >= 0, got {beat}")
        if beat > self.total_beats + 0.01:
            raise ValueError(
                f"beat {beat} is outside the timeline (total {self.total_beats})"
            )
        starts = [bar.start_beat for bar in self.bars]
        index = max(0, bisect_right(starts, beat + EPS) - 1)
        position = self.bars[index]
        offset = beat - position.start_beat
        if offset >= position.duration - EPS and index + 1 < len(self.bars):
            return self.bars[index + 1].bar, 0.0
        if offset < 0:
            return position.bar, 0.0
        return position.bar, min(offset, position.duration)

    def bar_at_beat(self, beat: float) -> BarPosition:
        bar, _ = self.beat_to_bar(beat)
        return self.bars[bar - 1]

    def bar_to_seconds(self, bar: int, beat_in_bar: float = 0.0) -> float:
        return self.beat_to_seconds(self.bar_to_beat(bar, beat_in_bar))

    def beat_to_seconds(self, beat: float) -> float:
        tempo = TempoMap.from_marks(self.tempo_map)
        return tempo.beat_to_seconds(beat)

    def seconds_to_beat(self, seconds: float) -> float:
        tempo = TempoMap.from_marks(self.tempo_map)
        return tempo.seconds_to_beat(seconds)

    def seconds_to_bar(self, seconds: float) -> tuple[int, float]:
        return self.beat_to_bar(self.seconds_to_beat(seconds))

    # ------------------------------------------------------------------ payload
    def as_dict(self) -> dict[str, Any]:
        """JSON-ready DTO; this is the contract the frontend consumes."""
        return {
            "bars": [bar.as_dict() for bar in self.bars],
            "tempo_map": [
                {"beat": round(mark.beat, 6), "bpm": round(mark.bpm, 6)}
                for mark in self.tempo_map
            ],
            "time_signature_events": [
                {
                    "beat": round(event.beat, 6),
                    "numerator": event.time_signature.numerator,
                    "denominator": event.time_signature.denominator,
                }
                for event in self.time_signature_events
            ],
            "total_beats": round(self.total_beats, 6),
            "duration_seconds": round(self.duration_seconds, 6),
            "warnings": list(self.warnings),
        }


def _time_signature_at(
    events: tuple[TimeSignatureEvent, ...],
    beat: float,
    *,
    default: TimeSignature,
) -> TimeSignature:
    current = default
    for event in sorted(events, key=lambda item: item.beat):
        if event.beat > beat + EPS:
            break
        current = event.time_signature
    return current
