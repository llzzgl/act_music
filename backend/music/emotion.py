"""Emotion presets that shape tempo, texture density and expression.

The presets are deliberately small and inspectable.  They do not change the
harmony or the melody; they only provide a recommended tempo and a few
interpretive biases that the texture arranger and expression layer apply on top
of the phrase analysis.  A user-supplied tempo always wins.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from backend.models.arrangement_plan import ArrangementPlan, PhrasePlan

EMOTION_KEYS = ("neutral", "passionate", "solemn", "reverent", "joyful")

_ALIASES = {
    "中性": "neutral",
    "激情": "passionate",
    "庄重": "solemn",
    "肃穆": "reverent",
    "欢乐": "joyful",
}


@dataclass(frozen=True)
class EmotionProfile:
    """A named interpretive preset."""

    key: str
    label: str
    recommended_tempo: int | None
    hd_offset: float
    vd_offset: int
    dynamic_offset: float
    velocity_scale: float
    articulation: str | None
    pedal: bool | None
    texture: str | None

    def __post_init__(self) -> None:
        if self.key not in EMOTION_KEYS:
            raise ValueError(f"unsupported emotion {self.key!r}")
        if self.recommended_tempo is not None and self.recommended_tempo <= 0:
            raise ValueError("recommended_tempo must be > 0")
        if self.articulation not in (None, "legato", "normal", "staccato"):
            raise ValueError(f"unsupported articulation {self.articulation!r}")
        if self.texture not in (None, "hymn", "ballad_arpeggio", "pop_wide"):
            raise ValueError(f"unsupported texture {self.texture!r}")
        if self.velocity_scale <= 0:
            raise ValueError("velocity_scale must be > 0")


EMOTIONS: dict[str, EmotionProfile] = {
    "neutral": EmotionProfile(
        key="neutral",
        label="中性",
        recommended_tempo=None,
        hd_offset=0.0,
        vd_offset=0,
        dynamic_offset=0.0,
        velocity_scale=1.0,
        articulation=None,
        pedal=None,
        texture=None,
    ),
    "passionate": EmotionProfile(
        key="passionate",
        label="激情",
        recommended_tempo=100,
        hd_offset=0.7,
        vd_offset=1,
        dynamic_offset=0.10,
        velocity_scale=1.08,
        articulation="legato",
        pedal=True,
        texture="pop_wide",
    ),
    "solemn": EmotionProfile(
        key="solemn",
        label="庄重",
        recommended_tempo=72,
        hd_offset=-0.3,
        vd_offset=0,
        dynamic_offset=0.02,
        velocity_scale=0.95,
        articulation="normal",
        pedal=True,
        texture="hymn",
    ),
    "reverent": EmotionProfile(
        key="reverent",
        label="肃穆",
        recommended_tempo=60,
        hd_offset=-0.8,
        vd_offset=-1,
        dynamic_offset=-0.12,
        velocity_scale=0.88,
        articulation="legato",
        pedal=True,
        texture="hymn",
    ),
    "joyful": EmotionProfile(
        key="joyful",
        label="欢乐",
        recommended_tempo=112,
        hd_offset=0.4,
        vd_offset=0,
        dynamic_offset=0.08,
        velocity_scale=1.04,
        articulation="staccato",
        pedal=False,
        texture="ballad_arpeggio",
    ),
}


def get_emotion(value: str | EmotionProfile | None) -> EmotionProfile:
    """Resolve a key, a Chinese alias or an already-built profile."""
    if isinstance(value, EmotionProfile):
        return value
    key = (value or "neutral").strip()
    key = _ALIASES.get(key, key)
    try:
        return EMOTIONS[key]
    except KeyError as exc:
        choices = ", ".join(EMOTION_KEYS)
        raise ValueError(f"unsupported emotion {value!r}; expected one of {choices}") from exc


def resolve_tempo(
    source_tempo: float,
    emotion: str | EmotionProfile | None,
    requested: float | None,
) -> float:
    """Return the explicit tempo, otherwise the emotion recommendation."""
    if requested is not None:
        return float(requested)
    profile = get_emotion(emotion)
    if profile.recommended_tempo is not None:
        return float(profile.recommended_tempo)
    return float(source_tempo)


def tempo_source(
    emotion: str | EmotionProfile | None,
    requested: float | None,
) -> str:
    if requested is not None:
        return "explicit"
    if get_emotion(emotion).recommended_tempo is not None:
        return "emotion"
    return "score"


def _adjusted_texture(phrase: PhrasePlan, profile: EmotionProfile) -> str:
    if profile.texture is None:
        return phrase.suggested_texture
    if profile.texture == "hymn":
        return "hymn"
    if profile.texture == "pop_wide":
        return "pop_wide" if phrase.tension >= 0.35 else "ballad_arpeggio"
    if profile.texture == "ballad_arpeggio":
        return "ballad_arpeggio"
    return phrase.suggested_texture


def apply_emotion(
    plan: ArrangementPlan,
    emotion: str | EmotionProfile | None = "neutral",
) -> ArrangementPlan:
    """Return a plan with emotion-biased density and texture, without changing harmony."""
    profile = get_emotion(emotion)
    if profile.key == "neutral":
        return plan
    phrases = tuple(
        replace(
            phrase,
            suggested_hd=round(
                max(0.5, min(3.0, phrase.suggested_hd + profile.hd_offset)), 2
            ),
            suggested_vd=max(1, min(4, phrase.suggested_vd + profile.vd_offset)),
            suggested_texture=_adjusted_texture(phrase, profile),
        )
        for phrase in plan.phrases
    )
    return replace(plan, phrases=phrases)
