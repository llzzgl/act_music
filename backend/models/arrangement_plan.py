"""Readable arrangement plan produced before any notes are generated.

Phase A of the arrangement work deliberately stops at analysis: the plan says
what the music is doing (phrases, harmonic functions, cadences, tension,
melodic shape) and what density/texture would suit each phrase.  It does not
change the rendered MIDI.  Keeping the plan as a plain dataclass makes it easy
to serialise for the CLI/API and, later, to edit in the workbench.

The plan is heuristic.  ``roman`` and ``cadence`` are explanatory labels, not
claims of a unique theoretical reading; ``notes`` records why a phrase was
classified the way it was.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from backend.models.song_score import EPS


@dataclass(frozen=True)
class AnalyzedChord:
    """One chord window with its tonal label and a local tension estimate."""

    symbol: str
    roman: str
    function: str
    root_pc: int
    quality: str
    bass_pc: int | None
    inversion: int
    degree: int | None
    start_beat: float
    duration: float
    tension: float

    def __post_init__(self) -> None:
        if not self.symbol:
            raise ValueError("chord symbol must not be empty")
        if not self.roman:
            raise ValueError("roman numeral must not be empty")
        if self.function not in ("T", "S", "D", "?"):
            raise ValueError(f"unsupported harmonic function {self.function!r}")
        if not 0 <= self.root_pc <= 11:
            raise ValueError(f"root_pc must be 0..11, got {self.root_pc!r}")
        if self.bass_pc is not None and not 0 <= self.bass_pc <= 11:
            raise ValueError(f"bass_pc must be 0..11, got {self.bass_pc!r}")
        if self.start_beat < -EPS:
            raise ValueError(f"start_beat must be >= 0, got {self.start_beat!r}")
        if self.duration <= EPS:
            raise ValueError(f"duration must be > 0, got {self.duration!r}")
        if not 0.0 <= self.tension <= 1.0:
            raise ValueError(f"tension must be 0..1, got {self.tension!r}")
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "duration", float(self.duration))
        object.__setattr__(self, "tension", float(self.tension))

    @property
    def end_beat(self) -> float:
        return self.start_beat + self.duration


@dataclass(frozen=True)
class PhrasePlan:
    """One phrase (normally 4 bars) and the arrangement hints derived for it."""

    index: int
    section: str
    start_bar: int
    end_bar: int
    start_beat: float
    end_beat: float
    chords: tuple[AnalyzedChord, ...]
    cadence: str
    cadence_bar: int | None
    tension: float
    melody_peak: int
    melody_peak_name: str
    melody_final: str
    melody_density: float
    suggested_hd: float
    suggested_vd: int
    suggested_texture: str
    notes: tuple[str, ...] = ()
    pickup_beats: float = 0.0
    start_offset_beats: float = 0.0

    def __post_init__(self) -> None:
        if self.index < 1:
            raise ValueError(f"phrase index starts at 1, got {self.index!r}")
        if not self.section:
            raise ValueError("phrase section must not be empty")
        if self.start_bar < 1 or self.end_bar < self.start_bar:
            raise ValueError(
                f"invalid phrase bars {self.start_bar}..{self.end_bar}"
            )
        if self.end_beat <= self.start_beat + EPS:
            raise ValueError("phrase end_beat must be after start_beat")
        if not 0.0 <= self.tension <= 1.0:
            raise ValueError(f"tension must be 0..1, got {self.tension!r}")
        if self.suggested_hd < 0:
            raise ValueError("suggested_hd must be >= 0")
        if not 1 <= self.suggested_vd <= 4:
            raise ValueError(f"suggested_vd must be 1..4, got {self.suggested_vd!r}")
        if not self.suggested_texture:
            raise ValueError("suggested_texture must not be empty")
        object.__setattr__(self, "start_beat", float(self.start_beat))
        object.__setattr__(self, "end_beat", float(self.end_beat))
        object.__setattr__(self, "tension", float(self.tension))
        object.__setattr__(self, "melody_density", float(self.melody_density))
        object.__setattr__(self, "suggested_hd", float(self.suggested_hd))
        object.__setattr__(self, "chords", tuple(self.chords))
        object.__setattr__(self, "notes", tuple(self.notes))

    @property
    def bar_count(self) -> int:
        return self.end_bar - self.start_bar + 1


@dataclass(frozen=True)
class ArrangementPlan:
    """Analysis-only arrangement plan for a parsed or recognised score."""

    song_id: str
    title: str
    key: str
    mode: str
    tempo: float
    time_signature: str
    bar_beats: float
    total_bars: int
    phrase_bars: int
    phrases: tuple[PhrasePlan, ...]
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.song_id:
            raise ValueError("song_id must not be empty")
        if self.tempo <= 0:
            raise ValueError(f"tempo must be > 0, got {self.tempo!r}")
        if self.bar_beats <= 0:
            raise ValueError(f"bar_beats must be > 0, got {self.bar_beats!r}")
        if self.total_bars < 1:
            raise ValueError("the plan needs at least one bar")
        if self.phrase_bars < 1:
            raise ValueError(f"phrase_bars must be >= 1, got {self.phrase_bars!r}")
        object.__setattr__(self, "tempo", float(self.tempo))
        object.__setattr__(self, "bar_beats", float(self.bar_beats))
        object.__setattr__(self, "phrases", tuple(self.phrases))
        object.__setattr__(self, "warnings", tuple(self.warnings))

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly nested dictionary (tuples become lists via json)."""
        return asdict(self)
