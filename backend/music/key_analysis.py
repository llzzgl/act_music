"""Local key detection and modulation segmentation.

The chord analyser needs to know whether a score stays in one key or modulates.
A key signature cannot answer that (C major and A minor share one), so this
module estimates the tonal centre from note durations and the diatonic scale of
each candidate key.

The model is deliberately simple and explainable:

* one pitch-class duration histogram per window,
* ``fit`` = share of the window's duration that is diatonic to a candidate
  key, plus a small tonic-emphasis bonus (to separate relative major/minor),
* a key change is only accepted when the new key beats the running key for
  several consecutive windows, so one chromatic passing chord does not count.

``fit`` is a heuristic ranking value in ``[0, 1]``, never a calibrated
probability.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.models.chord_event import KeySegment
from backend.models.song_score import EPS, MusicNote, SongScore
from backend.music.theory import MODE_STEPS, parse_key_name

#: Bonus for time spent on the candidate tonic (separates C major from A minor).
TONIC_EMPHASIS = 0.08
#: Cost of moving to a different key between two bars.
SWITCH_PENALTY = 0.12
#: Cost of starting in a key other than the one written in the score.
PRIOR_PENALTY = 0.6


@dataclass(frozen=True)
class KeyGuess:
    """Best key for one stretch of music."""

    tonic: int
    mode: str
    score: float


def _overlap(note: MusicNote, start: float, end: float) -> float:
    return max(0.0, min(note.end_beat, end) - max(note.start_beat, start))


def pitch_class_histogram(
    notes: list[MusicNote], start: float, end: float
) -> tuple[float, ...]:
    """Duration-weighted pitch-class histogram of the notes sounding in a window."""
    histogram = [0.0] * 12
    for note in notes:
        weight = _overlap(note, start, end)
        if weight > EPS:
            histogram[note.pitch % 12] += weight
    return tuple(histogram)


def key_fit(histogram: tuple[float, ...] | list[float], tonic: int, mode: str) -> float:
    """How well a pitch-class histogram fits one key (0 = none, 1 = perfect).

    The score is the diatonic share of the total duration plus ``TONIC_EMPHASIS``
    times the tonic's share, so C major wins over A minor when C is emphasized.
    """
    if mode not in MODE_STEPS:
        raise ValueError(f"unsupported key mode {mode!r}")
    if not 0 <= tonic <= 11:
        raise ValueError(f"tonic must be 0..11, got {tonic!r}")
    total = sum(histogram)
    if total <= EPS:
        return 0.0
    scale = {(tonic + step) % 12 for step in MODE_STEPS[mode]}
    inside = sum(weight for pc, weight in enumerate(histogram) if pc in scale)
    return inside / total + TONIC_EMPHASIS * histogram[tonic] / total


def diatonic_share(histogram: tuple[float, ...] | list[float], tonic: int, mode: str) -> float:
    """Share of the window duration that is diatonic to a key (no tonic bonus)."""
    if mode not in MODE_STEPS:
        raise ValueError(f"unsupported key mode {mode!r}")
    total = sum(histogram)
    if total <= EPS:
        return 0.0
    scale = {(tonic + step) % 12 for step in MODE_STEPS[mode]}
    return sum(weight for pc, weight in enumerate(histogram) if pc in scale) / total


def detect_key_in_window(notes: list[MusicNote], start: float, end: float) -> KeyGuess:
    """Return the best major/natural-minor key for one window."""
    histogram = pitch_class_histogram(notes, start, end)
    best = KeyGuess(0, "major", -1.0)
    for mode in ("major", "natural_minor"):
        for tonic in range(12):
            score = key_fit(histogram, tonic, mode)
            if score > best.score:
                best = KeyGuess(tonic, mode, score)
    return best


def detect_key(score: SongScore) -> KeyGuess:
    """Global key estimate over the whole score.

    The written key wins close calls: a short melody is often equally diatonic
    to its relative major or minor, and the key signature is better evidence
    than a few beats of tonic emphasis.
    """
    notes = list(score.performance_notes())
    best = detect_key_in_window(notes, 0.0, score.total_beats)
    tonic, mode = _initial_key(score)
    prior = key_fit(pitch_class_histogram(notes, 0.0, score.total_beats), tonic, mode)
    if prior + 0.05 >= best.score:
        return KeyGuess(tonic, mode, prior)
    return best


def _window_bounds(score: SongScore, window_beats: float | None) -> list[tuple[float, float]]:
    if window_beats is None:
        return [(measure.start_beat, measure.end_beat) for measure in score.measures]
    if window_beats <= EPS:
        raise ValueError(f"window_beats must be > 0, got {window_beats}")
    bounds: list[tuple[float, float]] = []
    start = 0.0
    while start < score.total_beats - EPS:
        bounds.append((start, min(start + window_beats, score.total_beats)))
        start += window_beats
    return bounds


def _initial_key(score: SongScore) -> tuple[int, str]:
    """The key the score claims to be in, mapped to an analysis mode."""
    if score.key_signature_events:
        event = score.key_signature_events[0]
        mode = "major" if event.mode == "major" else "natural_minor"
        return event.tonic, mode
    tonic, mode = parse_key_name(score.key)
    return tonic, "major" if mode == "major" else "natural_minor"


def detect_key_segments(
    score: SongScore,
    *,
    window_beats: float | None = None,
    switch_penalty: float = SWITCH_PENALTY,
    prior_penalty: float = PRIOR_PENALTY,
) -> tuple[KeySegment, ...]:
    """Detect contiguous key regions, returning ``()`` when no modulation occurs.

    A dynamic program assigns one of the 24 major/natural-minor keys to each
    bar.  Moving to a different key costs ``switch_penalty`` and starting in a
    key other than the score's written key costs ``prior_penalty``.  The result
    is the cheapest piecewise-constant key assignment, which keeps a single
    chromatic chord from relabelling the whole piece.

    The boundary is the first bar where the new key is clearly cheaper; music
    theory cannot always locate a phrase-level modulation exactly, so the
    segment start is a heuristic.
    """
    bounds = _window_bounds(score, window_beats)
    if not bounds:
        return ()
    notes = list(score.performance_notes())
    keys = [(tonic, mode) for mode in ("major", "natural_minor") for tonic in range(12)]

    costs: list[list[float]] = []
    diatonic: list[list[float]] = []
    for start, end in bounds:
        histogram = pitch_class_histogram(notes, start, end)
        costs.append([1.0 - key_fit(histogram, tonic, mode) for tonic, mode in keys])
        diatonic.append(
            [diatonic_share(histogram, tonic, mode) for tonic, mode in keys]
        )

    initial = _initial_key(score)
    size = len(keys)
    dp: list[list[float]] = [[0.0] * size for _ in bounds]
    back: list[list[int]] = [[0] * size for _ in bounds]
    for index, (tonic, mode) in enumerate(keys):
        dp[0][index] = costs[0][index] + (0.0 if (tonic, mode) == initial else prior_penalty)
    for row in range(1, len(bounds)):
        previous = dp[row - 1]
        best_index = min(range(size), key=previous.__getitem__)
        best_value = previous[best_index]
        # A key change is only considered when this bar has a note outside the
        # running key; otherwise the two keys are indistinguishable here and
        # switching would just label an innocuous chord as a modulation.
        can_switch = diatonic[row][best_index] < 1.0 - EPS
        for index in range(size):
            stay = previous[index]
            change = best_value + switch_penalty
            lookahead = all(
                diatonic[offset][index] >= 1.0 - EPS
                for offset in range(row, min(row + 2, len(bounds)))
            )
            if can_switch and lookahead and change + EPS < stay:
                dp[row][index] = costs[row][index] + change
                back[row][index] = best_index
            else:
                dp[row][index] = costs[row][index] + stay
                back[row][index] = index

    chosen = min(range(size), key=dp[-1].__getitem__)
    path = [chosen]
    for row in range(len(bounds) - 1, 0, -1):
        chosen = back[row][chosen]
        path.append(chosen)
    path.reverse()

    segments: list[KeySegment] = []
    segment_start = 0.0
    current = path[0]
    for index, key_index in enumerate(path):
        if key_index != current:
            segments.append(
                KeySegment(
                    start_beat=segment_start,
                    duration=bounds[index][0] - segment_start,
                    tonic=keys[current][0],
                    mode=keys[current][1],
                    score=key_fit(
                        pitch_class_histogram(
                            notes, segment_start, bounds[index][0]
                        ),
                        keys[current][0],
                        keys[current][1],
                    ),
                )
            )
            segment_start = bounds[index][0]
            current = key_index
    segments.append(
        KeySegment(
            start_beat=segment_start,
            duration=score.total_beats - segment_start,
            tonic=keys[current][0],
            mode=keys[current][1],
            score=key_fit(
                pitch_class_histogram(notes, segment_start, score.total_beats),
                keys[current][0],
                keys[current][1],
            ),
        )
    )
    segments = _prefer_resolution_tonic(segments, bounds, notes)
    bar = bounds[0][1] - bounds[0][0]
    merged = _merge_short_segments(segments, min_duration=2 * bar)
    return tuple(merged) if len(merged) > 1 else ()

def _merge_short_segments(
    segments: list[KeySegment], *, min_duration: float
) -> list[KeySegment]:
    """Fold segments shorter than ``min_duration`` into their neighbour.

    A one-bar key region is almost always a borrowed chord or a passing
    tonicisation, not a modulation, so it should not split the analysis.
    """
    if len(segments) <= 1:
        return segments
    merged: list[KeySegment] = []
    for segment in segments:
        if segment.duration + EPS >= min_duration or not merged:
            merged.append(segment)
            continue
        previous = merged[-1]
        merged[-1] = KeySegment(
            start_beat=previous.start_beat,
            duration=previous.duration + segment.duration,
            tonic=previous.tonic,
            mode=previous.mode,
            score=previous.score,
        )
    if len(merged) > 1 and merged[0].duration + EPS < min_duration:
        first = merged.pop(0)
        second = merged[0]
        merged[0] = KeySegment(
            start_beat=first.start_beat,
            duration=first.duration + second.duration,
            tonic=second.tonic,
            mode=second.mode,
            score=second.score,
        )
    return merged

def _prefer_resolution_tonic(
    segments: list[KeySegment],
    bounds: list[tuple[float, float]],
    notes: list[MusicNote],
) -> list[KeySegment]:
    """Prefer the key whose tonic is the bass of the region's final bar.

    A modulation is normally confirmed by a cadence: the last bar of the new
    region states the new tonic.  Aggregated fit alone cannot separate a
    dominant (V) region from its tonic, so the final bass is the tie-breaker.
    """
    refined: list[KeySegment] = []
    for index, segment in enumerate(segments):
        if index == 0 or len(bounds) < 2:
            refined.append(segment)
            continue
        region = [
            (start, end)
            for start, end in bounds
            if start + EPS >= segment.start_beat and end <= segment.end_beat + EPS
        ]
        if not region:
            refined.append(segment)
            continue
        last_start, last_end = region[-1]
        last_notes = [
            note
            for note in notes
            if last_start - EPS <= note.start_beat < last_end - EPS
        ]
        if not last_notes:
            refined.append(segment)
            continue
        bass_pc = min(last_notes, key=lambda note: note.pitch).pitch % 12
        histogram = pitch_class_histogram(notes, segment.start_beat, segment.end_beat)
        if diatonic_share(histogram, bass_pc, segment.mode) < 1.0 - EPS:
            refined.append(segment)
            continue
        # Aggregated fit can prefer a dominant region slightly (the dominant
        # bass is also diatonic); a cadence on the final bass is stronger
        # evidence than a 1-2% fit difference, so allow a small tolerance.
        if key_fit(histogram, bass_pc, segment.mode) + 0.15 < key_fit(
            histogram, segment.tonic, segment.mode
        ):
            refined.append(segment)
            continue
        refined.append(
            KeySegment(
                start_beat=segment.start_beat,
                duration=segment.duration,
                tonic=bass_pc,
                mode=segment.mode,
                score=key_fit(histogram, bass_pc, segment.mode),
            )
        )
    return refined
