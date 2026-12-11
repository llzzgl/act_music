"""Rigorous, music-theory- and CV-guided rhythm repair for Jianpu OMR bars.

Replaces naive proportional bar scaling (``dur * bar_beats / total_dur``) with a
three-layer repair pipeline:

1. **Discrete Music-Theory & Metric-Grid Solver**: Searches over valid
   power-of-two underline transforms (``x0.5``, ``x0.25``, ``x2``) and dot
   transforms (``x1.5``, ``/1.5``, ``x0.75``) to hit ``bar_beats`` exactly while
   aligning note boundaries to the meter's strong/compound subdivisions (e.g.
   beat 4 / ``1.5`` in ``6/8``).
2. **Song-Level Verified Template Prior**: Collects uncorrupted bars in the same
   score (where ``sum(dur) == bar_beats``) and prefers candidate solutions
   matching recurring rhythmic motifs of the same note count.
3. **Local CV Feature Verification**: When the source image is available and
   barlines align cleanly, inspects each note slot in the anomalous bar for
   horizontal underlines, augmentation dots, and prolongation dashes to bias the
   discrete solver toward visually supported durations.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from backend.models.song_score import TimeSignature

# Quantization unit for exact DP state (1/8 quarter-beat = 32nd note).
_UNIT = 0.125
_EPS = 1e-4

# Standard musical durations (in quarter-note beats) allowed as repaired values.
_VALID_DURATIONS: tuple[float, ...] = (
    0.125,
    0.25,
    0.375,
    0.5,
    0.75,
    1.0,
    1.25,
    1.5,
    1.75,
    2.0,
    2.5,
    3.0,
    3.5,
    4.0,
)

# (multiplier, edit_cost, label)
_TRANSFORM_PRIORS: tuple[tuple[float, float, str], ...] = (
    (1.0, 0.0, "keep"),
    (0.5, 0.90, "recover_underline"),
    (1.5, 1.00, "recover_dot"),
    (0.75, 1.25, "recover_underline_and_dot"),
    (2.0, 1.30, "drop_underline"),
    (1.0 / 1.5, 1.40, "drop_dot"),
    (0.25, 1.70, "recover_double_underline"),
    (0.375, 1.85, "recover_double_underline_and_dot"),
)


@dataclass(frozen=True)
class NoteCVEvidence:
    """Visual rhythm cues extracted from one note slot in the source image."""

    underline_count: int
    has_dot: bool
    dash_count: int
    estimated_duration: float
    confidence: float


@dataclass(frozen=True)
class BarRepairResult:
    """Outcome of repairing one bar's note/rest durations."""

    durations: tuple[float, ...]
    method: str
    ambiguous: bool
    cost: float
    cv_used: bool = False


class VerifiedRhythmLibrary:
    """Frequency-indexed library of uncorrupted bar rhythms from the same score."""

    def __init__(self, verified_bars: Sequence[Sequence[float]] = ()) -> None:
        self._by_len: dict[int, Counter[tuple[int, ...]]] = {}
        for bar in verified_bars:
            self.add(bar)

    def add(self, durations: Sequence[float]) -> None:
        if not durations:
            return
        key = tuple(max(1, round(d / _UNIT)) for d in durations)
        self._by_len.setdefault(len(key), Counter())[key] += 1

    def template_bonus(self, durations_units: Sequence[int]) -> float:
        counter = self._by_len.get(len(durations_units))
        if not counter:
            return 0.0
        freq = counter.get(tuple(durations_units), 0)
        if freq <= 0:
            return 0.0
        return -0.45 * min(2.5, math.log1p(freq))


def _snap_duration(value: float) -> float | None:
    best: float | None = None
    best_diff = 0.04
    for candidate in _VALID_DURATIONS:
        diff = abs(value - candidate)
        if diff <= best_diff:
            best_diff = diff
            best = candidate
    return best


def _is_compound_68(time_sig: TimeSignature) -> bool:
    return time_sig.numerator == 6 and time_sig.denominator == 8


def _boundary_score(
    start_units: int,
    end_units: int,
    bar_units: int,
    time_sig: TimeSignature,
) -> float:
    """Metric-grid alignment cost for a note spanning ``[start_units, end_units)``."""
    cost = 0.0
    if _is_compound_68(time_sig) and bar_units == 24:
        # 6/8: 1.5 beats = 12 units (compound half-bar), 0.5 beat = 4 units (eighth)
        if end_units == 12:
            cost -= 0.35
        if start_units < 12 < end_units and not (start_units == 0 and end_units == 24):
            cost += 0.45
        if end_units % 4 != 0:
            cost += 0.12
    elif time_sig.numerator == 4 and time_sig.denominator == 4 and bar_units == 32:
        if end_units == 16:
            cost -= 0.25
        if start_units < 16 < end_units and not (start_units == 0 and end_units == 32):
            cost += 0.35
        if end_units % 8 != 0:
            cost += 0.08
    elif time_sig.numerator == 3 and time_sig.denominator == 4 and bar_units == 24:
        if end_units in (8, 16):
            cost -= 0.15
        if end_units % 8 != 0:
            cost += 0.08
    return cost


def _note_candidates(
    raw_dur: float,
    bar_beats: float,
    cv_note: NoteCVEvidence | None,
) -> list[tuple[int, float]]:
    """Return ``[(units, cost), ...]`` for one note/rest."""
    by_units: dict[int, float] = {}
    for mult, base_cost, _label in _TRANSFORM_PRIORS:
        candidate = _snap_duration(raw_dur * mult)
        if candidate is None or candidate > bar_beats + _EPS:
            continue
        units = max(1, round(candidate / _UNIT))
        cost = base_cost
        if cv_note is not None and cv_note.confidence >= 0.35:
            cv_units = max(1, round(cv_note.estimated_duration / _UNIT))
            if units == cv_units:
                cost -= 0.65 * cv_note.confidence
            elif mult == 1.0:
                cost += 0.45 * cv_note.confidence
        prev = by_units.get(units)
        if prev is None or cost < prev:
            by_units[units] = cost

    if not by_units:
        fallback_units = max(1, min(round(bar_beats / _UNIT), round(raw_dur / _UNIT)))
        by_units[fallback_units] = 0.0
    return sorted(by_units.items(), key=lambda item: (item[1], item[0]))


def repair_bar_durations(
    raw_durations: Sequence[float],
    time_sig: TimeSignature,
    *,
    bar_beats: float | None = None,
    template_library: VerifiedRhythmLibrary | None = None,
    cv_evidence: Sequence[NoteCVEvidence] | None = None,
    top_k: int = 6,
) -> BarRepairResult:
    """Repair an anomalous bar's durations to sum exactly to ``bar_beats``."""
    target_beats = float(bar_beats if bar_beats is not None else time_sig.bar_beats)
    n = len(raw_durations)
    if n == 0:
        return BarRepairResult(durations=(), method="empty", ambiguous=False, cost=0.0)

    total_raw = sum(raw_durations)
    if abs(total_raw - target_beats) <= 0.05:
        return BarRepairResult(
            durations=tuple(float(d) for d in raw_durations),
            method="already_valid",
            ambiguous=False,
            cost=0.0,
        )

    bar_units = max(1, round(target_beats / _UNIT))
    cv_aligned = cv_evidence is not None and len(cv_evidence) == n
    candidates_per_note = [
        _note_candidates(
            raw_durations[i],
            target_beats,
            cv_evidence[i] if cv_aligned else None,
        )
        for i in range(n)
    ]

    # DP table: states[cum_units] = list of (cost, path_tuple)
    states: dict[int, list[tuple[float, tuple[int, ...]]]] = {0: [(0.0, ())]}
    for idx in range(n):
        next_states: dict[int, list[tuple[float, tuple[int, ...]]]] = {}
        remaining = n - 1 - idx
        cands = candidates_per_note[idx]
        for cur_u, paths in states.items():
            for dur_u, step_cost in cands:
                nxt_u = cur_u + dur_u
                if nxt_u + remaining > bar_units:
                    continue
                if idx == n - 1 and nxt_u != bar_units:
                    continue
                metric_cost = _boundary_score(cur_u, nxt_u, bar_units, time_sig)
                bucket = next_states.setdefault(nxt_u, [])
                for base_c, path in paths:
                    bucket.append((base_c + step_cost + metric_cost, (*path, dur_u)))
        # Prune each bucket to top_k
        states = {
            u: sorted(bucket, key=lambda item: item[0])[:top_k]
            for u, bucket in next_states.items()
        }
        if not states:
            break

    solutions = states.get(bar_units, [])
    if not solutions:
        # Proportional fallback quantized to 0.125-beat grid
        scale = target_beats / total_raw if total_raw > 0 else 1.0
        scaled: list[float] = []
        cursor = 0.0
        for idx, dur in enumerate(raw_durations):
            if idx == n - 1:
                val = max(0.05, round((target_beats - cursor) / _UNIT) * _UNIT)
            else:
                val = max(_UNIT, round((dur * scale) / _UNIT) * _UNIT)
            scaled.append(val)
            cursor += val
        return BarRepairResult(
            durations=tuple(scaled),
            method="proportional_fallback",
            ambiguous=True,
            cost=99.0,
            cv_used=cv_aligned,
        )

    # Apply Layer 2 template prior
    rescored: list[tuple[float, tuple[int, ...], bool]] = []
    for cost, path in solutions:
        bonus = template_library.template_bonus(path) if template_library is not None else 0.0
        rescored.append((cost + bonus, path, bonus < 0.0))
    rescored.sort(key=lambda item: item[0])

    best_cost, best_path, used_template = rescored[0]
    ambiguous = len(rescored) > 1 and (rescored[1][0] - best_cost) < 0.25
    if cv_aligned:
        method = "discrete_cv"
    elif used_template:
        method = "discrete_template"
    else:
        method = "discrete_metric"

    return BarRepairResult(
        durations=tuple(round(u * _UNIT, 6) for u in best_path),
        method=method,
        ambiguous=ambiguous,
        cost=round(best_cost, 4),
        cv_used=cv_aligned,
    )


# ---------------------------------------------------------------------------
# Layer 3: Local CV feature extractor for Jianpu bars (underlines, dots, dashes)
# ---------------------------------------------------------------------------

def _group_rows(indices: Sequence[int], max_gap: int = 2) -> list[tuple[int, int]]:
    if not indices:
        return []
    groups: list[tuple[int, int]] = []
    start = indices[0]
    prev = indices[0]
    for idx in indices[1:]:
        if idx - prev <= max_gap:
            prev = idx
        else:
            groups.append((start, prev))
            start = idx
            prev = idx
    groups.append((start, prev))
    return groups


def extract_cv_bar_features(
    image_path: str | Path | None,
    bar_note_counts: Sequence[int],
) -> dict[int, list[NoteCVEvidence]]:
    """Extract per-note underline/dot/dash evidence per bar from the source image.

    Returns a mapping ``{bar_number (1-based): [NoteCVEvidence, ...]}`` only for
    bars where CV barline segmentation aligns cleanly with ``bar_note_counts``.
    """
    if image_path is None or not bar_note_counts:
        return {}
    path = Path(image_path)
    if not path.is_file():
        return {}

    try:
        import cv2
        import numpy as np
    except ImportError:
        return {}

    gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.size == 0:
        return {}

    h, w = gray.shape
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Detect vertical barlines via connected components
    n_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(binary, 8)
    barline_boxes: list[tuple[int, int, int, int]] = []
    min_bh = max(16, int(h * 0.012))
    max_bh = max(40, int(h * 0.09))
    for i in range(1, n_labels):
        x, y, bw, bh, area = stats[i]
        if min_bh <= bh <= max_bh and bw <= max(5, int(bh * 0.22)) and area >= bh * 0.65:
            barline_boxes.append((int(x), int(y), int(bw), int(bh)))

    if len(barline_boxes) < 4:
        return {}

    median_bh = float(np.median([b[3] for b in barline_boxes]))
    # Cluster barlines into staff/melody rows by vertical center
    barline_boxes.sort(key=lambda b: b[1] + b[3] / 2.0)
    row_clusters: list[list[tuple[int, int, int, int]]] = []
    for box in barline_boxes:
        cy = box[1] + box[3] / 2.0
        if not row_clusters:
            row_clusters.append([box])
            continue
        prev_cy = float(np.mean([b[1] + b[3] / 2.0 for b in row_clusters[-1]]))
        if abs(cy - prev_cy) <= median_bh * 0.8:
            row_clusters[-1].append(box)
        else:
            row_clusters.append([box])

    # Keep genuine melody rows (>= 2 barlines)
    melody_rows = [sorted(r, key=lambda b: b[0]) for r in row_clusters if len(r) >= 2]
    if not melody_rows:
        return {}

    # Build (row_y0, row_y1, x_start, x_end) bar bounding boxes
    cv_bars: list[tuple[int, int, int, int]] = []
    for row in melody_rows:
        y0 = max(0, min(b[1] for b in row) - int(median_bh * 0.35))
        y1 = min(h, max(b[1] + b[3] for b in row) + int(median_bh * 0.55))
        # Deduplicate very close barlines (e.g., double barlines ||)
        xs: list[int] = []
        for b in row:
            if not xs or b[0] - xs[-1] > median_bh * 0.8:
                xs.append(b[0])
        if len(xs) < 2:
            continue
        # Check if there's an implicit opening bar before the first barline
        first_x = xs[0]
        if first_x > w * 0.14:
            left_margin = max(0, int(w * 0.03))
            left_slice = binary[y0:y1, left_margin:first_x - 3]
            if left_slice.size > 0 and int((left_slice > 0).sum()) > median_bh * 3:
                cv_bars.append((y0, y1, left_margin, first_x))
        for j in range(len(xs) - 1):
            cv_bars.append((y0, y1, xs[j] + 3, xs[j + 1] - 2))

    if len(cv_bars) != len(bar_note_counts):
        return {}

    result: dict[int, list[NoteCVEvidence]] = {}
    for bar_idx, (bbox, expected_notes) in enumerate(zip(cv_bars, bar_note_counts), start=1):
        if expected_notes <= 0:
            continue
        y0, y1, x0, x1 = bbox
        if x1 - x0 < expected_notes * 8 or y1 - y0 < 12:
            continue
        patch = binary[y0:y1, x0:x1]
        evidences = _analyze_bar_patch(patch, expected_notes, median_bh)
        if evidences:
            result[bar_idx] = evidences
    return result


def _analyze_bar_patch(
    patch: object,
    expected_notes: int,
    digit_height_est: float,
) -> list[NoteCVEvidence]:
    import numpy as np

    arr = np.asarray(patch)
    ph, pw = arr.shape
    # Find primary digit band vertically (band with peak horizontal ink density)
    row_ink = (arr > 0).sum(axis=1)
    if row_ink.max() == 0:
        return []

    # Estimate digit baseline row and bottom of digits
    peak_row = int(np.argmax(row_ink))
    half_band = max(5, int(digit_height_est * 0.45))
    digit_top = max(0, peak_row - half_band)
    digit_bot = min(ph, peak_row + half_band)

    # Split horizontally into expected_notes slots using vertical projection minima
    digit_band = arr[digit_top:digit_bot, :]
    col_ink = (digit_band > 0).sum(axis=0)
    non_empty = np.where(col_ink > 0)[0]
    if len(non_empty) == 0:
        return []
    x_min, x_max = int(non_empty[0]), int(non_empty[-1]) + 1
    span = max(expected_notes * 4, x_max - x_min)

    evidences: list[NoteCVEvidence] = []
    for k in range(expected_notes):
        sx0 = max(0, x_min + round(k * span / expected_notes) - 2)
        sx1 = min(pw, x_min + round((k + 1) * span / expected_notes) + 2)
        if sx1 <= sx0:
            continue
        slot_w = sx1 - sx0

        # 1. Underlines: horizontal ink rows directly below digit_bot
        under_y0 = min(ph, digit_bot)
        under_y1 = min(ph, digit_bot + max(6, int(digit_height_est * 0.55)))
        underline_count = 0
        if under_y1 > under_y0:
            under_patch = arr[under_y0:under_y1, sx0:sx1]
            row_cov = (under_patch > 0).sum(axis=1) / max(1, slot_w)
            line_rows = [int(r) for r in np.where(row_cov >= 0.42)[0]]
            underline_count = min(2, len(_group_rows(line_rows, max_gap=1)))

        # 2. Augmentation dot / dash to the right side of the slot
        right_x0 = min(sx1, sx0 + int(slot_w * 0.55))
        right_patch = arr[digit_top:digit_bot, right_x0:sx1]
        has_dot = False
        dash_count = 0
        if right_patch.size > 0:
            import cv2

            n_c, _l, c_stats, _ = cv2.connectedComponentsWithStats((right_patch > 0).astype(np.uint8), 8)
            dh = max(6, digit_bot - digit_top)
            for c_idx in range(1, n_c):
                _cx, cy, cw, ch, area = c_stats[c_idx]
                if 2 <= cw <= dh * 0.35 and 2 <= ch <= dh * 0.35 and area >= 3:
                    if dh * 0.25 <= cy + ch / 2.0 <= dh * 0.85:
                        has_dot = True
                elif cw >= dh * 0.35 and ch <= max(4, dh * 0.22):
                    if dh * 0.3 <= cy + ch / 2.0 <= dh * 0.7:
                        dash_count += 1

        base = (1.0 + dash_count) / (2.0 ** underline_count)
        est = base * (1.5 if has_dot else 1.0)
        snapped = _snap_duration(est) or est
        conf = 0.65 if (underline_count > 0 or has_dot or dash_count > 0) else 0.45
        evidences.append(
            NoteCVEvidence(
                underline_count=underline_count,
                has_dot=has_dot,
                dash_count=dash_count,
                estimated_duration=snapped,
                confidence=conf,
            )
        )
    return evidences
