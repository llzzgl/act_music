"""Data models for the Musical Transition Engine (P0/P1).

Separates source playback coordinates, target entry analysis, lyric-to-note
alignment, and bridge/interlude planning so live segues never conflate two
different positions on the score timeline.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from backend.models.song_score import EPS

TransitionStrategy = Literal["immediate", "phrase_end"]
BridgeLengthChoice = Literal["direct", "1", "2", "4", "auto"]


@dataclass(frozen=True)
class LyricAlignment:
    """Optional syllable/word-level alignment to melody notes."""

    lyric_id: str
    syllable: str
    start_beat: float
    end_beat: float
    note_ids: tuple[str, ...] = ()
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if not self.lyric_id:
            raise ValueError("lyric_id must not be empty")
        if self.end_beat < self.start_beat - EPS:
            raise ValueError("LyricAlignment end_beat must be >= start_beat")
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "end_beat", float(self.end_beat))
        object.__setattr__(self, "note_ids", tuple(str(item) for item in self.note_ids))
        object.__setattr__(self, "confidence", float(max(0.0, min(1.0, self.confidence))))


@dataclass(frozen=True)
class SourcePhraseEnd:
    """Resolved ending of the currently sounding phrase in the source coordinate."""

    phrase_id: str
    end_beat: float
    last_melody_note_id: str | None
    note_release_beat: float
    pedal_release_beat: float | None
    cadence_type: str
    confidence: float
    source_priority: str  # lyric_alignment | manual_phrase | arrangement_plan | melody_rest | measure_end
    degraded_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TargetEntry:
    """Resolved entry geometry of a target segment in its own coordinate."""

    segment_id: str
    bar_start_beat: float
    pickup_offset_beats: float
    vocal_entry_beat: float
    accompaniment_preroll_beats: float
    downbeat_beat: float
    time_signature: str
    entry_confidence: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BridgePlan:
    """Generated or reused piano bridge between source release and target entry."""

    bridge_plan_id: str
    bars: int
    duration_beats: float
    source_chord: str
    cadence_type: str
    target_chord: str
    target_key: str
    target_pickup_beats: float
    chord_progression: tuple[str, ...]
    style: str
    reused_existing: bool = False
    fallback_used: bool = False
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TransitionPlan:
    """Authoritative musical transition plan executed by both WAV and MIDI."""

    request_id: str
    source_segment_id: str
    target_segment_id: str
    requested_at_beat: float
    source_phrase_end_beat: float
    source_release_beat: float
    source_stop_beat: float
    target_audio_start_beat: float
    target_vocal_entry_beat: float
    transition_strategy: TransitionStrategy
    bridge_enabled: bool
    bridge_bars: int
    bridge_plan_id: str | None
    confidence: float
    reason: str
    degraded_reason: str | None = None
    source_phrase_end: SourcePhraseEnd | None = None
    target_entry: TargetEntry | None = None
    bridge_plan: BridgePlan | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
