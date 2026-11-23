"""Phrase-level expression policy for the texture arrangement.

The expression layer turns the descriptive :class:`ArrangementPlan` into a small,
inspectable set of performance decisions: a dynamic level per phrase, an
articulation, a sustain-pedal policy and an optional cadence fill.  It does not
invent new harmony; it only shapes how the existing texture is played.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import pi, sin

from backend.models.arrangement_plan import ArrangementPlan, PhrasePlan
from backend.music.emotion import EmotionProfile, get_emotion

MIN_DYNAMIC = 0.35
MAX_DYNAMIC = 1.0


@dataclass(frozen=True)
class PhraseExpression:
    """Performance decisions for one phrase."""

    phrase_index: int
    start_beat: float
    end_beat: float
    dynamic: float
    articulation: str  # "legato" | "normal" | "staccato"
    pedal: bool
    fill: str  # "none" | "scale" | "arpeggio"
    fill_beats: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.dynamic <= 1.0:
            raise ValueError(f"dynamic must be 0..1, got {self.dynamic}")
        if self.articulation not in ("legato", "normal", "staccato"):
            raise ValueError(f"unsupported articulation {self.articulation!r}")
        if self.fill not in ("none", "scale", "arpeggio"):
            raise ValueError(f"unsupported fill {self.fill!r}")
        if self.fill_beats < 0:
            raise ValueError("fill_beats must be >= 0")


@dataclass(frozen=True)
class ExpressionPlan:
    """Expression decisions aligned with the arrangement phrases."""

    phrases: tuple[PhraseExpression, ...]
    warnings: tuple[str, ...] = ()
    emotion: str = "neutral"

    def at_beat(self, beat: float) -> PhraseExpression | None:
        for phrase in self.phrases:
            if phrase.start_beat - 1e-6 <= beat < phrase.end_beat - 1e-6:
                return phrase
        return self.phrases[-1] if self.phrases else None


def _clamp(value: float, low: float = MIN_DYNAMIC, high: float = MAX_DYNAMIC) -> float:
    return max(low, min(high, value))


def _expression_for(
    phrase: PhrasePlan,
    *,
    index: int,
    count: int,
    bar_beats: float,
    profile: EmotionProfile,
) -> PhraseExpression:
    # A gentle arch: phrase starts are slightly softer, the middle of the song
    # opens up, and the final phrase relaxes.  Tension adds local weight.
    position = (index + 0.5) / max(1, count)
    arch = sin(pi * position)
    dynamic = _clamp(0.43 + 0.30 * arch + 0.28 * phrase.tension)
    if phrase.cadence == "PAC":
        dynamic = _clamp(dynamic + 0.04)
    if index == count - 1:
        dynamic = _clamp(dynamic - 0.12)
    dynamic = _clamp(dynamic + profile.dynamic_offset)

    if profile.articulation is not None:
        articulation = profile.articulation
    elif phrase.suggested_texture == "hymn" and phrase.bar_count <= 1:
        articulation = "staccato"
    elif phrase.tension >= 0.62 and phrase.cadence in ("HC", "deceptive"):
        articulation = "normal"
    else:
        articulation = "legato"

    if profile.pedal is False:
        pedal = False
    elif profile.pedal is True:
        pedal = True
    else:
        pedal = phrase.suggested_texture != "pop_wide" and phrase.tension < 0.78
    if phrase.cadence in ("HC", "IAC", "PAC") and index < count - 1:
        fill = "arpeggio" if phrase.tension >= 0.45 else "scale"
        fill_beats = min(1.5, 0.5 * bar_beats)
    else:
        fill = "none"
        fill_beats = 0.0

    return PhraseExpression(
        phrase_index=phrase.index,
        start_beat=phrase.start_beat,
        end_beat=phrase.end_beat,
        dynamic=round(dynamic, 4),
        articulation=articulation,
        pedal=pedal,
        fill=fill,
        fill_beats=fill_beats,
    )


def build_expression_plan(
    plan: ArrangementPlan,
    *,
    bar_beats: float,
    emotion: str | EmotionProfile | None = "neutral",
) -> ExpressionPlan:
    """Derive a deterministic expression plan from phrase tension and cadences."""
    if bar_beats <= 0:
        raise ValueError("bar_beats must be > 0")
    profile = get_emotion(emotion)
    if not plan.phrases:
        return ExpressionPlan(
            phrases=(), warnings=("no phrases to express",), emotion=profile.key
        )
    expressions = tuple(
        _expression_for(
            phrase,
            index=index,
            count=len(plan.phrases),
            bar_beats=bar_beats,
            profile=profile,
        )
        for index, phrase in enumerate(plan.phrases)
    )
    warnings: list[str] = []
    if all(item.fill == "none" for item in expressions):
        warnings.append("no cadence fill was selected for this plan")
    return ExpressionPlan(
        phrases=expressions, warnings=tuple(warnings), emotion=profile.key
    )


def dynamic_velocity(base: float, dynamic: float, *, accent: int = 0) -> int:
    """Map a base velocity and a 0..1 dynamic to a safe MIDI velocity."""
    value = base * (0.78 + 0.34 * _clamp(dynamic)) + accent
    return max(1, min(127, round(value)))
