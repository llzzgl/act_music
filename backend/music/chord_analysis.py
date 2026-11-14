"""Heuristic chord inference from a melodic :class:`SongScore`.

Phase 2 only needs enough harmony to feed the phase-1 arranger after parsing a
MusicXML melody, so the scoring is deliberately small and explainable:

    score = sum(overlap with chord tones, weighted by metric position)
          + bass-note agreement
          + progression bonus
          + cadence bonus

Minor keys are not arranged yet. Parsing still accepts them; the error is
raised here so the boundary between "read a score" and "arrange a score" stays
explicit (AGENTS.md 5.3 and the phase-2 plan).
"""

from __future__ import annotations

from backend.models.chord_event import (
    ChordAnalysis,
    ChordCandidate,
    ChordEvent,
    ChordSource,
)
from backend.models.song_score import EPS, Chord, MusicNote, SongScore
from backend.music.theory import (
    CHORD_INTERVALS,
    ChordSpec,
    chord_symbol,
    diatonic_chord,
    parse_key_name,
)

MINOR_KEY_MESSAGE = "Unsupported harmony mode: minor key"
"""Error text required by the phase-2 specification."""

_NON_CHORD_TONE_PENALTY = 0.6
_STRONG_BEAT_WEIGHT = 1.6
_BASS_ROOT_BONUS = 0.8
_FIRST_CHORD_TONIC_BONUS = 0.4
_FINAL_TONIC_BONUS = 1.5
_FINAL_DOMINANT_BONUS = 0.5
_DIMINISHED_PENALTY = 0.2

#: Bonus for a root motion, keyed by (previous degree, current degree).
_PROGRESSION_BONUS: dict[tuple[int, int], float] = {
    (5, 1): 1.5,
    (4, 1): 1.2,
    (2, 5): 1.0,
    (6, 4): 0.8,
    (1, 5): 0.8,
    (3, 6): 0.6,
    (1, 4): 0.6,
    (5, 6): 0.5,
}


class UnsupportedHarmonyError(ValueError):
    """The score's key is outside the harmony model (currently minor keys)."""


def resolve_key(score: SongScore) -> tuple[int, str]:
    """Return ``(tonic_pitch_class, mode)`` for a score, honouring key events."""
    if score.key_signature_events:
        first = score.key_signature_events[0]
        return first.tonic, first.mode
    return parse_key_name(score.key)


def diatonic_candidates(tonic_pc: int) -> tuple[ChordSpec, ...]:
    """All seven diatonic triads of a major key, in degree order."""
    return tuple(diatonic_chord(tonic_pc, degree) for degree in range(1, 8))


def _chord_pitch_classes(spec: ChordSpec) -> frozenset[int]:
    return frozenset(
        (spec.root_pc + interval) % 12 for interval in CHORD_INTERVALS[spec.quality]
    )


def _overlap(note: MusicNote, start: float, end: float) -> float:
    return max(0.0, min(note.end_beat, end) - max(note.start_beat, start))


def _bass_note(notes: list[MusicNote], start: float, end: float) -> MusicNote | None:
    sounding = [note for note in notes if _overlap(note, start, end) > EPS]
    if not sounding:
        return None
    return min(sounding, key=lambda note: (note.pitch, note.start_beat))


def _context_bonus(
    spec: ChordSpec,
    degree: int,
    previous_degree: int | None,
    first_window: bool,
    last_window: bool,
) -> float:
    bonus = 0.0
    if previous_degree is not None:
        bonus += _PROGRESSION_BONUS.get((previous_degree, degree), 0.0)
    if first_window and degree == 1:
        bonus += _FIRST_CHORD_TONIC_BONUS
    if last_window and degree == 1:
        bonus += _FINAL_TONIC_BONUS
    if last_window and degree == 5:
        bonus += _FINAL_DOMINANT_BONUS
    if spec.quality == "dim":
        bonus -= _DIMINISHED_PENALTY
    return bonus


def score_candidate(
    notes: list[MusicNote],
    start: float,
    end: float,
    degree: int,
    spec: ChordSpec,
    *,
    previous_degree: int | None,
    first_window: bool,
    last_window: bool,
) -> float:
    """Score one candidate triad against the notes sounding in a window."""
    pcs = _chord_pitch_classes(spec)
    total = 0.0
    for note in notes:
        overlap = _overlap(note, start, end)
        if overlap <= EPS:
            continue
        weight = _STRONG_BEAT_WEIGHT if note.start_beat <= start + 1.0 - EPS else 1.0
        contribution = 1.0 if note.pitch % 12 in pcs else -_NON_CHORD_TONE_PENALTY
        total += overlap * weight * contribution

    bass = _bass_note(notes, start, end)
    if bass is not None and bass.pitch % 12 == spec.root_pc:
        total += _BASS_ROOT_BONUS
    return total + _context_bonus(spec, degree, previous_degree, first_window, last_window)


def analyze_chords(
    score: SongScore,
    *,
    window_beats: float | None = None,
    top_k: int = 3,
) -> ChordAnalysis:
    """Infer ranked, editable chord events (one window per bar by default).

    Every window keeps its top ``top_k`` candidates so a user interface can show
    alternatives and let the user override the automatic choice.  ``score``
    values are heuristic and uncalibrated; they are not probabilities.
    """
    if top_k < 1:
        raise ValueError(f"top_k must be >= 1, got {top_k}")

    tonic, mode = resolve_key(score)
    if mode != "major":
        raise UnsupportedHarmonyError(MINOR_KEY_MESSAGE)

    total_beats = score.total_beats
    if total_beats <= EPS:
        raise ValueError("cannot infer chords for an empty score")

    notes = list(score.performance_notes())
    candidates = diatonic_candidates(tonic)

    if window_beats is None:
        windows = [(measure.start_beat, measure.end_beat) for measure in score.measures]
    else:
        if window_beats <= EPS:
            raise ValueError(f"window_beats must be > 0, got {window_beats}")
        windows = []
        start = 0.0
        while start < total_beats - EPS:
            windows.append((start, min(start + window_beats, total_beats)))
            start += window_beats

    events: list[ChordEvent] = []
    previous_degree: int | None = None
    for index, (start, end) in enumerate(windows):
        scored = [
            (
                score_candidate(
                    notes,
                    start,
                    end,
                    degree,
                    spec,
                    previous_degree=previous_degree,
                    first_window=index == 0,
                    last_window=index == len(windows) - 1,
                ),
                degree,
                spec,
            )
            for degree, spec in enumerate(candidates, start=1)
        ]
        # Highest score wins; ties fall back to the lower scale degree so the
        # result is deterministic across Python versions.
        ranked = sorted(scored, key=lambda item: (item[0], -item[1]), reverse=True)
        _, _, spec = ranked[0]
        events.append(
            ChordEvent(
                root_pc=spec.root_pc,
                quality=spec.quality,
                start_beat=start,
                duration=end - start,
                symbol=chord_symbol(spec.root_pc, spec.quality),
                candidates=tuple(
                    ChordCandidate(
                        root_pc=candidate_spec.root_pc,
                        quality=candidate_spec.quality,
                        score=round(float(candidate_score), 6),
                        symbol=chord_symbol(candidate_spec.root_pc, candidate_spec.quality),
                    )
                    for candidate_score, _, candidate_spec in ranked[:top_k]
                ),
                confidence=None,
                source=ChordSource.INFERRED,
            )
        )
        previous_degree = ranked[0][1]

    if not events:  # pragma: no cover - guarded by total_beats
        raise ValueError("chord inference produced no chords")

    key_signature = score.key_signature or score.key
    return ChordAnalysis(
        key_signature=key_signature,
        tonal_center=score.tonal_center or key_signature,
        events=tuple(events),
    )


def infer_chords(
    score: SongScore,
    *,
    window_beats: float | None = None,
) -> tuple[Chord, ...]:
    """Infer one diatonic chord per window (one bar unless overridden)."""
    return analyze_chords(score, window_beats=window_beats).to_chords()


def roman_numeral(degree: int) -> str:
    """Roman-numeral label used in reports (e.g. ``V`` for degree 5)."""
    if not 1 <= degree <= 7:
        raise ValueError(f"degree must be 1..7, got {degree}")
    return ("I", "II", "III", "IV", "V", "VI", "VII")[degree - 1]
