"""Global, section-aware arrangement plan.

The phrase analyser describes the *source* score (one pass, fixed phrase
windows).  A performance can prepend an intro, repeat the body and append an
outro, so every layer after that point needs a plan in arrangement coordinates.
This module builds that global view and applies its gentle density arc to the
generic accompaniment patterns.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from backend.models.arrangement_plan import ArrangementPlan
from backend.models.song_score import MusicNote, SongScore

_SECTION_INTRO = "intro"
_SECTION_BODY = "body"
_SECTION_INTERLUDE = "interlude"
_SECTION_OUTRO = "outro"


@dataclass(frozen=True)
class GlobalPhrase:
    index: int
    section: str
    source_phrase: int
    start_bar: int
    end_bar: int
    start_beat: float
    end_beat: float
    density: float
    texture: str
    cadence: str
    tension: float = 0.0

    @property
    def bar_count(self) -> int:
        return self.end_bar - self.start_bar + 1


@dataclass(frozen=True)
class GlobalSection:
    name: str
    kind: str
    start_bar: int
    end_bar: int
    start_beat: float
    end_beat: float
    density: float
    texture: str
    phrase_indices: tuple[int, ...] = ()

    @property
    def bar_count(self) -> int:
        return self.end_bar - self.start_bar + 1


@dataclass(frozen=True)
class GlobalArrangementPlan:
    song_id: str
    title: str
    key: str
    mode: str
    tempo: float
    total_bars: int
    total_beats: float
    bar_beats: float
    pattern: str
    emotion: str
    melody_mode: str
    sections: tuple[GlobalSection, ...]
    phrases: tuple[GlobalPhrase, ...]
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.total_bars < 1:
            raise ValueError("total_bars must be >= 1")
        if self.total_beats <= 0:
            raise ValueError("total_beats must be > 0")
        if self.bar_beats <= 0:
            raise ValueError("bar_beats must be > 0")
        if not self.sections:
            raise ValueError("a global plan needs at least one section")
        cursor = 1
        for section in self.sections:
            if section.start_bar != cursor:
                raise ValueError(
                    f"global sections must be contiguous: expected {cursor}, "
                    f"got {section.start_bar}"
                )
            if section.end_bar < section.start_bar:
                raise ValueError("section end_bar must be >= start_bar")
            cursor = section.end_bar + 1
        if cursor - 1 != self.total_bars:
            raise ValueError(
                f"global sections must cover {self.total_bars} bars, got {cursor - 1}"
            )
        for phrase in self.phrases:
            if not 1 <= phrase.start_bar <= phrase.end_bar <= self.total_bars:
                raise ValueError("phrase bars must lie inside the arrangement")
            if phrase.end_beat <= phrase.start_beat:
                raise ValueError("phrase end_beat must be > start_beat")

    def section_at_bar(self, bar: int) -> GlobalSection | None:
        for section in self.sections:
            if section.start_bar <= bar <= section.end_bar:
                return section
        return None

    def section_at_beat(self, beat: float) -> GlobalSection | None:
        for section in self.sections:
            if section.start_beat - 1e-9 <= beat < section.end_beat - 1e-9:
                return section
        return None

    def phrase_at_beat(self, beat: float) -> GlobalPhrase | None:
        for phrase in self.phrases:
            if phrase.start_beat - 1e-9 <= beat < phrase.end_beat - 1e-9:
                return phrase
        return None

    def density_curve(self) -> tuple[float, ...]:
        return tuple(section.density for section in self.sections)

    def as_dict(self) -> dict[str, object]:
        return {
            "song_id": self.song_id,
            "title": self.title,
            "key": self.key,
            "mode": self.mode,
            "tempo": self.tempo,
            "total_bars": self.total_bars,
            "total_beats": self.total_beats,
            "bar_beats": self.bar_beats,
            "pattern": self.pattern,
            "emotion": self.emotion,
            "melody_mode": self.melody_mode,
            "density_curve": list(self.density_curve()),
            "sections": [
                {
                    "name": section.name,
                    "kind": section.kind,
                    "start_bar": section.start_bar,
                    "end_bar": section.end_bar,
                    "start_beat": section.start_beat,
                    "end_beat": section.end_beat,
                    "density": section.density,
                    "texture": section.texture,
                    "phrase_indices": list(section.phrase_indices),
                }
                for section in self.sections
            ],
            "phrases": [
                {
                    "index": phrase.index,
                    "section": phrase.section,
                    "source_phrase": phrase.source_phrase,
                    "start_bar": phrase.start_bar,
                    "end_bar": phrase.end_bar,
                    "start_beat": phrase.start_beat,
                    "end_beat": phrase.end_beat,
                    "density": phrase.density,
                    "texture": phrase.texture,
                    "cadence": phrase.cadence,
                }
                for phrase in self.phrases
            ],
            "warnings": list(self.warnings),
        }


def _source_sequence(
    source: SongScore,
    *,
    intro_bars: int,
    body_repeats: int,
    interlude_bars: int,
    outro_bars: int,
) -> list[tuple[int, float, float]]:
    """Return ``(source_bar, start_beat, duration)`` for every arrangement bar."""
    bars = source.timeline().bars
    if not bars:
        raise ValueError("the source score has no measures")
    n = len(bars)
    intro_source = [bars[i % n] for i in range(max(0, intro_bars))]
    interlude_source = [
        bars[(n - interlude_bars + i) % n] for i in range(max(0, interlude_bars))
    ]
    outro_source = [bars[(n - outro_bars + i) % n] for i in range(max(0, outro_bars))]
    result: list[tuple[int, float, float]] = []
    cursor = 0.0
    for _ in range(max(0, intro_bars)):
        bar = intro_source[len(result)]
        result.append((bar.bar, cursor, bar.duration))
        cursor += bar.duration
    for _ in range(body_repeats):
        for bar in bars:
            result.append((bar.bar, cursor, bar.duration))
            cursor += bar.duration
    for bar in interlude_source:
        result.append((bar.bar, cursor, bar.duration))
        cursor += bar.duration
    for index in range(max(0, outro_bars)):
        bar = outro_source[index]
        result.append((bar.bar, cursor, bar.duration))
        cursor += bar.duration
    if len(result) != intro_bars + n * body_repeats + interlude_bars + outro_bars:
        raise ValueError("internal bar sequence mismatch")
    return result


def build_global_plan(
    source: SongScore,
    phrase_plan: ArrangementPlan,
    *,
    intro_bars: int,
    body_repeats: int,
    outro_bars: int,
    pattern: str,
    emotion: str,
    melody_mode: str,
    interlude_bars: int = 0,
) -> GlobalArrangementPlan:
    """Build an arrangement-coordinate plan from the source phrase analysis."""
    if intro_bars < 0 or interlude_bars < 0 or outro_bars < 0:
        raise ValueError("intro/interlude/outro bar counts must be >= 0")
    if body_repeats < 1:
        raise ValueError("body_repeats must be >= 1")
    source_bars = len(source.timeline().bars)
    if source_bars == 0:
        raise ValueError("the source score has no measures")
    body_bars = source_bars
    total_bars = (
        intro_bars + body_bars * body_repeats + interlude_bars + outro_bars
    )
    sequence = _source_sequence(
        source,
        intro_bars=intro_bars,
        body_repeats=body_repeats,
        interlude_bars=interlude_bars,
        outro_bars=outro_bars,
    )

    def span(start_bar: int, end_bar: int) -> tuple[float, float]:
        start_beat = sequence[start_bar - 1][1]
        last = sequence[end_bar - 1]
        return start_beat, last[1] + last[2]

    sections: list[GlobalSection] = []
    if intro_bars:
        start_beat, end_beat = span(1, intro_bars)
        sections.append(
            GlobalSection(
                name="intro",
                kind=_SECTION_INTRO,
                start_bar=1,
                end_bar=intro_bars,
                start_beat=start_beat,
                end_beat=end_beat,
                density=0.8,
                texture="sparse",
            )
        )
    body_start_bar = intro_bars + 1
    for repeat in range(body_repeats):
        start_bar = body_start_bar + repeat * body_bars
        start_beat, end_beat = span(start_bar, start_bar + body_bars - 1)
        density = (
            sum(phrase.suggested_hd for phrase in phrase_plan.phrases)
            / len(phrase_plan.phrases)
            if phrase_plan.phrases
            else 1.0
        )
        sections.append(
            GlobalSection(
                name="body" if repeat == 0 else f"body_{repeat + 1}",
                kind=_SECTION_BODY,
                start_bar=start_bar,
                end_bar=start_bar + body_bars - 1,
                start_beat=start_beat,
                end_beat=end_beat,
                density=density,
                texture="phrase",
            )
        )
    if interlude_bars:
        start_bar = intro_bars + body_bars * body_repeats + 1
        start_beat, end_beat = span(start_bar, start_bar + interlude_bars - 1)
        sections.append(
            GlobalSection(
                name="interlude",
                kind=_SECTION_INTERLUDE,
                start_bar=start_bar,
                end_bar=start_bar + interlude_bars - 1,
                start_beat=start_beat,
                end_beat=end_beat,
                density=1.2,
                texture="breakdown",
            )
        )
    if outro_bars:
        start_bar = total_bars - outro_bars + 1
        start_beat, end_beat = span(start_bar, total_bars)
        sections.append(
            GlobalSection(
                name="outro",
                kind=_SECTION_OUTRO,
                start_bar=start_bar,
                end_bar=total_bars,
                start_beat=start_beat,
                end_beat=end_beat,
                density=0.7,
                texture="sustain",
            )
        )

    # A section only knows its own bar range; phrase indices are resolved after
    # the phrase list exists, so build phrases first and then link them.
    phrases: list[GlobalPhrase] = []
    bar_to_source = {index + 1: item[0] for index, item in enumerate(sequence)}
    for section in sections:
        if section.kind == _SECTION_INTERLUDE:
            continue
        for source_phrase in phrase_plan.phrases:
            bars = [
                bar
                for bar in range(section.start_bar, section.end_bar + 1)
                if source_phrase.start_bar
                <= bar_to_source[bar]
                <= source_phrase.end_bar
            ]
            if not bars:
                continue
            first, last = bars[0], bars[-1]
            start_beat = sequence[first - 1][1]
            last_bar = sequence[last - 1]
            phrases.append(
                GlobalPhrase(
                    index=len(phrases) + 1,
                    section=section.name,
                    source_phrase=source_phrase.index,
                    start_bar=first,
                    end_bar=last,
                    start_beat=start_beat,
                    end_beat=last_bar[1] + last_bar[2],
                    density=float(source_phrase.suggested_hd),
                    texture=source_phrase.suggested_texture,
                    cadence=source_phrase.cadence,
                    tension=float(source_phrase.tension),
                )
            )
    linked_sections: list[GlobalSection] = []
    for section in sections:
        indices = tuple(
            phrase.index for phrase in phrases if phrase.section == section.name
        )
        linked_sections.append(replace(section, phrase_indices=indices))
    warnings: list[str] = []
    if not phrases:
        warnings.append("no phrases could be mapped to the arrangement")
    if intro_bars == 0:
        warnings.append("the arrangement has no intro")
    if interlude_bars == 0:
        warnings.append("the arrangement has no interlude")
    if outro_bars == 0:
        warnings.append("the arrangement has no outro")
    return GlobalArrangementPlan(
        song_id=source.song_id,
        title=source.title,
        key=source.key,
        mode=phrase_plan.mode,
        tempo=float(source.tempo),
        total_bars=total_bars,
        total_beats=sum(item[2] for item in sequence),
        bar_beats=phrase_plan.bar_beats,
        pattern=pattern,
        emotion=emotion,
        melody_mode=melody_mode,
        sections=tuple(linked_sections),
        phrases=tuple(phrases),
        warnings=tuple(warnings),
    )


def apply_global_dynamics(
    notes: Iterable[MusicNote], plan: GlobalArrangementPlan
) -> list[MusicNote]:
    """Apply a small section/phrase density arc to generic pattern velocities."""
    result: list[MusicNote] = []
    for note in notes:
        phrase = plan.phrase_at_beat(note.start_beat)
        section = plan.section_at_beat(note.start_beat)
        if phrase is not None:
            factor = 0.84 + 0.06 * min(3.0, phrase.density) / 3.0
        elif section is not None and section.kind == _SECTION_INTRO:
            factor = 0.82
        elif section is not None and section.kind == _SECTION_OUTRO:
            factor = 0.80
        elif section is not None and section.kind == _SECTION_INTERLUDE:
            factor = 0.88
        else:
            factor = 0.90
        if section is not None and section.kind == _SECTION_INTRO:
            factor = min(factor, 0.82)
        elif section is not None and section.kind == _SECTION_OUTRO:
            factor = min(factor, 0.80)
        elif section is not None and section.kind == _SECTION_INTERLUDE:
            factor = min(factor, 0.88)
        velocity = max(1, min(127, round(note.velocity * factor)))
        result.append(replace(note, velocity=velocity))
    return result
