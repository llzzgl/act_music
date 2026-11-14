"""Heuristic chord inference from a melodic :class:`SongScore`.

Stage 3 accepts major, natural-minor and harmonic-minor keys and reports
inversions.  The scoring stays deliberately small and explainable:

    score = sum(overlap with chord tones, weighted by metric position)
          + bass-note agreement for the candidate inversion
          + progression bonus
          + cadence bonus

A key signature alone cannot distinguish C major from A minor, so the score's
``tonal_center`` (set by the parser / user) is kept separate from
``key_signature``.  Minor keys use the natural minor by default; when the
raised seventh appears anywhere in the score, harmonic minor is assumed so the
dominant triad is major.

Scores are heuristic rankings, never probabilities; an editable UI should show
the top candidates and let the user override them.
"""

from __future__ import annotations

from backend.models.chord_event import (
    ChordAnalysis,
    ChordCandidate,
    ChordEvent,
    ChordSource,
)
from backend.models.song_score import EPS, Chord, MusicNote, SongScore
from backend.music.key_analysis import detect_key_segments
from backend.music.theory import (
    CHORD_INTERVALS,
    MODE_STEPS,
    PITCH_CLASS_NAMES,
    ChordSpec,
    chord_bass_pc,
    chord_symbol,
    diatonic_sevenths,
    diatonic_triads,
    parse_key_name,
)

MINOR_KEY_MESSAGE = "Unsupported harmony mode: minor key"
"""Retained for callers that still catch the old phase-2 error text."""

_NON_CHORD_TONE_PENALTY = 0.6
_STRONG_BEAT_WEIGHT = 1.6
_BASS_MATCH_BONUS = 1.0
#: Mild preference for root position; an inversion must be supported by the bass.
_INVERSION_PENALTY = 0.35
_FIRST_CHORD_TONIC_BONUS = 0.4
_FINAL_TONIC_BONUS = 1.5
_FINAL_DOMINANT_BONUS = 0.5
_DIMINISHED_PENALTY = 0.2
#: Seventh chords must earn their extra tone; without it every triad would tie.
_SEVENTH_PENALTY = 0.9
#: A seventh chord with the fifth in the bass (2nd inversion) is rare in this style.
_SEVENTH_SECOND_INVERSION_PENALTY = 0.7
_HALF_DIMINISHED_PENALTY = 0.1
#: Chords borrowed from the parallel mode are common but need evidence.
_BORROWED_PENALTY = 0.8
#: A secondary dominant is a strong local signal; keep it behind diatonic chords.
_SECONDARY_DOMINANT_PENALTY = 1.0
#: Suspended and augmented colours are only chosen when they clearly fit.
_SUSPENDED_PENALTY = 0.4
_AUGMENTED_PENALTY = 0.4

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
    """The score's key is outside the supported harmony model."""


def resolve_key(score: SongScore) -> tuple[int, str]:
    """Return ``(tonic_pitch_class, mode)`` for a score, honouring key events."""
    if score.key_signature_events:
        first = score.key_signature_events[0]
        return first.tonic, first.mode
    return parse_key_name(score.key)


def analysis_mode(score: SongScore) -> str:
    """Choose the harmony mode: major, natural minor or harmonic minor."""
    tonic, key_mode = resolve_key(score)
    if key_mode == "major":
        return "major"
    leading_tone = (tonic + 11) % 12
    if any(note.pitch % 12 == leading_tone for note in score.performance_notes()):
        return "harmonic_minor"
    return "natural_minor"


def diatonic_candidates(tonic_pc: int, mode: str = "major") -> tuple[ChordSpec, ...]:
    """All seven diatonic triads of a key, in degree order."""
    return diatonic_triads(tonic_pc, mode=mode)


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
    if spec.quality == "m7b5":
        bonus -= _HALF_DIMINISHED_PENALTY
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
    inversion: int = 0,
    penalty: float = 0.0,
) -> float:
    """Score one candidate chord/inversion against the notes in a window.

    ``penalty`` is the candidate's prior cost (borrowed chord, secondary
    dominant, suspended colour, ...); it is subtracted after the evidence terms
    so the ranking stays explainable.
    """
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
    if bass is not None and bass.pitch % 12 == chord_bass_pc(spec.root_pc, spec.quality, inversion):
        total += _BASS_MATCH_BONUS
    total -= _INVERSION_PENALTY * inversion
    if len(spec.intervals) == 4:
        total -= _SEVENTH_PENALTY
        if inversion == 2:
            total -= _SEVENTH_SECOND_INVERSION_PENALTY
    return total + _context_bonus(
        spec, degree, previous_degree, first_window, last_window
    ) - penalty


def _candidate_pool(tonic_pc: int, mode: str) -> list[tuple[int, ChordSpec, float]]:
    """Build the deduplicated candidate list for one key.

    Entries are ``(degree, spec, penalty)``.  ``degree`` is ``0`` for chords
    that are not diatonic in the key; those never receive a progression bonus.
    Diatonic triads and sevenths come first, then modal mixture (parallel mode),
    secondary dominants, and finally suspended / augmented colours.
    """
    pool: dict[tuple[int, str], tuple[int, ChordSpec, float]] = {}

    def add(degree: int, spec: ChordSpec, penalty: float) -> None:
        key = (spec.root_pc, spec.quality)
        current = pool.get(key)
        if current is None or penalty < current[2]:
            pool[key] = (degree, spec, penalty)

    for degree, triad in enumerate(diatonic_triads(tonic_pc, mode=mode), 1):
        add(degree, triad, 0.0)
    for degree, seventh in enumerate(diatonic_sevenths(tonic_pc, mode=mode), 1):
        if seventh is not None:
            add(degree, seventh, 0.0)

    parallel = "natural_minor" if mode == "major" else "major"
    for triad in diatonic_triads(tonic_pc, mode=parallel):
        add(0, triad, _BORROWED_PENALTY)
    for seventh in diatonic_sevenths(tonic_pc, mode=parallel):
        if seventh is not None:
            add(0, seventh, _BORROWED_PENALTY + 0.2)

    steps = MODE_STEPS[mode]
    for degree in range(1, 8):
        target = (tonic_pc + steps[degree - 1]) % 12
        add(0, _spec((target + 7) % 12, "dom7"), _SECONDARY_DOMINANT_PENALTY)
        add(0, _spec((target + 7) % 12, "maj"), _SECONDARY_DOMINANT_PENALTY + 0.2)

    for offset, quality in ((0, "sus4"), (7, "sus4"), (0, "sus2")):
        add(0, _spec((tonic_pc + offset) % 12, quality), _SUSPENDED_PENALTY)
    for offset in (0, 4):
        add(0, _spec((tonic_pc + offset) % 12, "aug"), _AUGMENTED_PENALTY)

    return list(pool.values())


def _spec(root_pc: int, quality: str) -> ChordSpec:
    return ChordSpec(root_pc=root_pc % 12, quality=quality, symbol=chord_symbol(root_pc, quality))


def _local_key(
    segments: tuple, tonic_pc: int, mode: str, start: float
) -> tuple[int, str]:
    for segment in segments:
        if segment.start_beat - EPS <= start < segment.end_beat - EPS:
            if segment.tonic == tonic_pc and mode == "harmonic_minor":
                return segment.tonic, mode
            return segment.tonic, segment.mode
    return tonic_pc, mode


def _tonal_center_label(tonic_pc: int, mode: str) -> str:
    if mode == "major":
        return f"{PITCH_CLASS_NAMES[tonic_pc]} major"
    return f"{PITCH_CLASS_NAMES[tonic_pc]} minor"


def analyze_chords(
    score: SongScore,
    *,
    window_beats: float | None = None,
    top_k: int = 3,
    detect_modulation: bool = True,
) -> ChordAnalysis:
    """Infer ranked, editable chord events (one window per bar by default).

    Each window keeps its top ``top_k`` distinct chords (one best inversion per
    root/quality pair) so a UI can offer alternatives.  Inversions are chosen by
    matching the lowest sounding note to the candidate bass tone.

    When ``detect_modulation`` is true, local keys are estimated first; windows
    in a modulated region are scored against their own key and the resulting
    segments are reported on the analysis.
    """
    if top_k < 1:
        raise ValueError(f"top_k must be >= 1, got {top_k}")

    tonic, _key_mode = resolve_key(score)
    mode = analysis_mode(score)

    total_beats = score.total_beats
    if total_beats <= EPS:
        raise ValueError("cannot infer chords for an empty score")

    notes = list(score.performance_notes())
    segments = (
        detect_key_segments(score, window_beats=window_beats)
        if detect_modulation
        else ()
    )
    pools: dict[tuple[int, str], list[tuple[int, ChordSpec, float]]] = {}

    def pool_for(local_tonic: int, local_mode: str) -> list[tuple[int, ChordSpec, float]]:
        key = (local_tonic, local_mode)
        if key not in pools:
            pools[key] = _candidate_pool(local_tonic, local_mode)
        return pools[key]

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
    previous_key: tuple[int, str] | None = None
    for index, (start, end) in enumerate(windows):
        local_tonic, local_mode = _local_key(segments, tonic, mode, start)
        if previous_key is not None and (local_tonic, local_mode) != previous_key:
            # A modulation breaks the progression context; do not reward a
            # cadence across the key change.
            previous_degree = None
        previous_key = (local_tonic, local_mode)

        best_by_chord: dict[tuple[int, str], tuple[float, int, int, ChordSpec]] = {}
        for degree, spec, penalty in pool_for(local_tonic, local_mode):
            for inversion in range(len(spec.intervals)):
                candidate_score = score_candidate(
                    notes,
                    start,
                    end,
                    degree,
                    spec,
                    previous_degree=previous_degree,
                    first_window=index == 0,
                    last_window=index == len(windows) - 1,
                    inversion=inversion,
                    penalty=penalty,
                )
                chord_key = (spec.root_pc, spec.quality)
                current = best_by_chord.get(chord_key)
                if current is None or (candidate_score, -inversion) > (current[0], -current[2]):
                    best_by_chord[chord_key] = (candidate_score, degree, inversion, spec)

        # Highest score wins; ties prefer the lower scale degree, then root position.
        ranked = sorted(
            best_by_chord.values(),
            key=lambda item: (item[0], -item[1], -item[2]),
            reverse=True,
        )
        _selected_score, selected_degree, selected_inversion, selected_spec = ranked[0]
        events.append(
            ChordEvent(
                root_pc=selected_spec.root_pc,
                quality=selected_spec.quality,
                start_beat=start,
                duration=end - start,
                bass_pc=chord_bass_pc(
                    selected_spec.root_pc, selected_spec.quality, selected_inversion
                ),
                inversion=selected_inversion,
                symbol=chord_symbol(
                    selected_spec.root_pc, selected_spec.quality, selected_inversion
                ),
                candidates=tuple(
                    ChordCandidate(
                        root_pc=candidate_spec.root_pc,
                        quality=candidate_spec.quality,
                        score=round(float(candidate_score), 6),
                        bass_pc=chord_bass_pc(
                            candidate_spec.root_pc, candidate_spec.quality, candidate_inversion
                        ),
                        inversion=candidate_inversion,
                        symbol=chord_symbol(
                            candidate_spec.root_pc,
                            candidate_spec.quality,
                            candidate_inversion,
                        ),
                    )
                    for candidate_score, _, candidate_inversion, candidate_spec in ranked[:top_k]
                ),
                confidence=None,
                source=ChordSource.INFERRED,
            )
        )
        previous_degree = selected_degree

    if not events:  # pragma: no cover - guarded by total_beats
        raise ValueError("chord inference produced no chords")

    key_signature = score.key_signature or score.key
    warnings: list[str] = []
    tonal_center = score.tonal_center or _tonal_center_label(tonic, mode)
    if segments:
        first = segments[0]
        tonal_center = score.tonal_center or _tonal_center_label(first.tonic, first.mode)
        for segment in segments[1:]:
            warnings.append(
                f"modulation to {_tonal_center_label(segment.tonic, segment.mode)} "
                f"at beat {segment.start_beat:g}"
            )
    return ChordAnalysis(
        key_signature=key_signature,
        tonal_center=tonal_center,
        events=tuple(events),
        warnings=tuple(warnings),
        key_segments=segments,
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
