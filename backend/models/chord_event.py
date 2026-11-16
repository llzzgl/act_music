"""Editable chord events for stage 3: analysis -> manual correction -> re-arrange.

A :class:`Chord` records only the final harmony.  Stage 3 needs more: every
window keeps its ranked candidates, how it was decided, whether the user locked
it, and which arrangement version it produced.  These dataclasses are the
stable contract for that workflow; the analysis algorithm fills them in
:mod:`backend.music.chord_analysis`, the API/frontend will edit them later.

Design rules
------------
* ``score`` is a heuristic, uncalibrated ranking value -- never presented as a
  probability.  ``confidence`` exists for future calibrated models and must be
  in ``[0, 1]`` when present.
* ``source`` distinguishes automatic inference, MusicXML annotations and
  manual edits.
* ``is_locked`` means a later analysis pass must not overwrite the event.
* A digest of the chord events is stored with each rendered arrangement so a
  manual edit can mark old MIDI/WAV files as stale.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from backend.models.song_score import EPS, QUALITY_SYMBOLS, Chord


class ChordSource(str, Enum):
    """Where a chord event came from."""

    INFERRED = "inferred"
    MUSICXML = "musicxml"
    PRINTED = "printed"
    MANUAL = "manual"


@dataclass(frozen=True)
class ChordCandidate:
    """One ranked option for a chord window."""

    root_pc: int
    quality: str
    score: float
    bass_pc: int | None = None
    inversion: int = 0
    symbol: str = ""

    def __post_init__(self) -> None:
        if not 0 <= self.root_pc <= 11:
            raise ValueError(f"root_pc must be 0..11, got {self.root_pc!r}")
        if self.quality not in QUALITY_SYMBOLS:
            raise ValueError(f"unsupported chord quality {self.quality!r}")
        if self.bass_pc is not None and not 0 <= self.bass_pc <= 11:
            raise ValueError(f"bass_pc must be 0..11, got {self.bass_pc!r}")
        if not 0 <= self.inversion <= 3:
            raise ValueError(f"inversion must be 0..3, got {self.inversion!r}")
        object.__setattr__(self, "root_pc", int(self.root_pc))
        object.__setattr__(self, "bass_pc", None if self.bass_pc is None else int(self.bass_pc))
        object.__setattr__(self, "inversion", int(self.inversion))
        object.__setattr__(self, "score", float(self.score))
        object.__setattr__(self, "symbol", self.symbol or QUALITY_SYMBOLS[self.quality])


@dataclass(frozen=True)
class ChordEvent:
    """One editable chord window on the absolute beat timeline."""

    root_pc: int
    quality: str
    start_beat: float
    duration: float
    bass_pc: int | None = None
    inversion: int = 0
    symbol: str = ""
    candidates: tuple[ChordCandidate, ...] = ()
    confidence: float | None = None
    source: ChordSource = ChordSource.INFERRED
    is_locked: bool = False

    def __post_init__(self) -> None:
        if not 0 <= self.root_pc <= 11:
            raise ValueError(f"root_pc must be 0..11, got {self.root_pc!r}")
        if self.quality not in QUALITY_SYMBOLS:
            raise ValueError(f"unsupported chord quality {self.quality!r}")
        if self.start_beat < -EPS:
            raise ValueError(f"start_beat must be >= 0, got {self.start_beat!r}")
        if self.duration <= EPS:
            raise ValueError(f"duration must be > 0, got {self.duration!r}")
        if self.bass_pc is not None and not 0 <= self.bass_pc <= 11:
            raise ValueError(f"bass_pc must be 0..11, got {self.bass_pc!r}")
        if not 0 <= self.inversion <= 3:
            raise ValueError(f"inversion must be 0..3, got {self.inversion!r}")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be 0..1, got {self.confidence!r}")
        object.__setattr__(self, "root_pc", int(self.root_pc))
        object.__setattr__(self, "bass_pc", None if self.bass_pc is None else int(self.bass_pc))
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        object.__setattr__(self, "symbol", self.symbol or QUALITY_SYMBOLS[self.quality])
        object.__setattr__(self, "candidates", tuple(self.candidates))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration

    def to_chord(self) -> Chord:
        """The plain :class:`Chord` consumed by the arranger."""
        return Chord(
            symbol=self.symbol,
            root_pc=self.root_pc,
            quality=self.quality,
            start_beat=self.start_beat,
            duration=self.duration,
            bass_pc=self.bass_pc,
        )

    def manually_edited(self, **changes: object) -> ChordEvent:
        """Return a locked copy with ``source='manual'``.

        Callers are responsible for recomputing ``symbol``/``bass_pc`` when the
        root or quality changes.
        """
        changes.setdefault("source", ChordSource.MANUAL)
        changes.setdefault("is_locked", True)
        return replace(self, **changes)


@dataclass(frozen=True)
class KeySegment:
    """A stretch of music analysed in one local key.

    ``tonic`` is a pitch class and ``mode`` is one of the theory modes
    (``major``, ``natural_minor`` or ``harmonic_minor``).  ``score`` is the
    correlation value of the winning key profile in ``[-1, 1]``; it is a
    heuristic, not a probability.
    """

    start_beat: float
    duration: float
    tonic: int
    mode: str
    score: float = 0.0

    def __post_init__(self) -> None:
        if self.start_beat < -EPS:
            raise ValueError(f"start_beat must be >= 0, got {self.start_beat!r}")
        if self.duration <= EPS:
            raise ValueError(f"duration must be > 0, got {self.duration!r}")
        if not 0 <= self.tonic <= 11:
            raise ValueError(f"tonic must be 0..11, got {self.tonic!r}")
        if self.mode not in ("major", "natural_minor", "harmonic_minor"):
            raise ValueError(f"unsupported mode {self.mode!r}")
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        object.__setattr__(self, "tonic", int(self.tonic))
        object.__setattr__(self, "score", float(self.score))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration


@dataclass(frozen=True)
class ChordAnalysis:
    """Result of one analysis pass over a score.

    ``key_signature`` is what the score writes; ``tonal_center`` is what the
    analysis (or the user) believes the music centres on.  For many scores they
    coincide, but C major and A minor share a key signature, so they must not be
    conflated.

    ``key_segments`` records local key regions when the analysis detected a
    modulation; the first segment (if any) starts at beat 0 and the list is
    contiguous.  An empty tuple means the score was analysed in one global key.
    """

    key_signature: str
    tonal_center: str
    events: tuple[ChordEvent, ...]
    warnings: tuple[str, ...] = ()
    key_segments: tuple[KeySegment, ...] = ()

    @property
    def digest(self) -> str:
        """Digest of the current chord decisions, for arrangement staleness."""
        return chord_digest(self.events)

    @property
    def modulations(self) -> tuple[KeySegment, ...]:
        """Segments after the first one, i.e. the detected key changes."""
        return self.key_segments[1:]

    def to_chords(self) -> tuple[Chord, ...]:
        return tuple(event.to_chord() for event in self.events)


def chord_digest(events: tuple[ChordEvent, ...]) -> str:
    """Stable digest of the chord decisions (used for stale-arrangement checks)."""
    payload = [
        {
            "root_pc": event.root_pc,
            "quality": event.quality,
            "bass_pc": event.bass_pc,
            "inversion": event.inversion,
            "start_beat": round(event.start_beat, 6),
            "duration": round(event.duration, 6),
            "source": event.source.value,
            "is_locked": event.is_locked,
        }
        for event in events
    ]
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ArrangementVersion:
    """A rendered arrangement and the chord state it was built from."""

    version: int
    chords_digest: str
    midi_path: str
    wav_path: str | None = None
    created_at: str = ""

    def __post_init__(self) -> None:
        if self.version <= 0:
            raise ValueError(f"version must be > 0, got {self.version!r}")
        if len(self.chords_digest) != 64:
            raise ValueError("chords_digest must be a 64-character sha256 hex digest")

    def is_stale(self, current_digest: str) -> bool:
        """True when the chord events changed after this arrangement was rendered."""
        return current_digest != self.chords_digest


def candidate_to_dict(candidate: ChordCandidate) -> dict[str, Any]:
    return {
        "root_pc": candidate.root_pc,
        "quality": candidate.quality,
        "score": candidate.score,
        "bass_pc": candidate.bass_pc,
        "inversion": candidate.inversion,
        "symbol": candidate.symbol,
    }


def candidate_from_dict(data: dict[str, Any]) -> ChordCandidate:
    return ChordCandidate(
        root_pc=int(data["root_pc"]),
        quality=str(data["quality"]),
        score=float(data.get("score", 0.0)),
        bass_pc=None if data.get("bass_pc") is None else int(data["bass_pc"]),
        inversion=int(data.get("inversion", 0)),
        symbol=str(data.get("symbol", "")),
    )


def event_to_dict(event: ChordEvent) -> dict[str, Any]:
    return {
        "root_pc": event.root_pc,
        "quality": event.quality,
        "start_beat": event.start_beat,
        "duration": event.duration,
        "bass_pc": event.bass_pc,
        "inversion": event.inversion,
        "symbol": event.symbol,
        "confidence": event.confidence,
        "source": event.source.value,
        "is_locked": event.is_locked,
        "candidates": [candidate_to_dict(item) for item in event.candidates],
    }


def event_from_dict(data: dict[str, Any]) -> ChordEvent:
    return ChordEvent(
        root_pc=int(data["root_pc"]),
        quality=str(data["quality"]),
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        bass_pc=None if data.get("bass_pc") is None else int(data["bass_pc"]),
        inversion=int(data.get("inversion", 0)),
        symbol=str(data.get("symbol", "")),
        candidates=tuple(candidate_from_dict(item) for item in data.get("candidates", [])),
        confidence=data.get("confidence"),
        source=ChordSource(str(data.get("source", "inferred"))),
        is_locked=bool(data.get("is_locked", False)),
    )


def segment_to_dict(segment: KeySegment) -> dict[str, Any]:
    return {
        "start_beat": segment.start_beat,
        "duration": segment.duration,
        "tonic": segment.tonic,
        "mode": segment.mode,
        "score": segment.score,
    }


def segment_from_dict(data: dict[str, Any]) -> KeySegment:
    return KeySegment(
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        tonic=int(data["tonic"]),
        mode=str(data["mode"]),
        score=float(data.get("score", 0.0)),
    )


def analysis_to_dict(analysis: ChordAnalysis) -> dict[str, Any]:
    return {
        "key_signature": analysis.key_signature,
        "tonal_center": analysis.tonal_center,
        "warnings": list(analysis.warnings),
        "events": [event_to_dict(event) for event in analysis.events],
        "key_segments": [segment_to_dict(segment) for segment in analysis.key_segments],
    }


def analysis_from_dict(data: dict[str, Any]) -> ChordAnalysis:
    return ChordAnalysis(
        key_signature=str(data["key_signature"]),
        tonal_center=str(data["tonal_center"]),
        events=tuple(event_from_dict(item) for item in data.get("events", [])),
        warnings=tuple(str(item) for item in data.get("warnings", [])),
        key_segments=tuple(segment_from_dict(item) for item in data.get("key_segments", [])),
    )
