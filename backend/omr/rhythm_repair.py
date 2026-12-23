"""Rigorous, music-theory- and CV-guided rhythm repair for Jianpu OMR bars.

Replaces naive proportional bar scaling (``dur * bar_beats / total_dur``) with a
three-layer repair and verification pipeline:

1. **Discrete Music-Theory & Metric-Grid Solver**: Searches over valid
   power-of-two underline transforms (``x0.5``, ``x0.25``, ``x2``) and dot
   transforms (``x1.5``, ``/1.5``, ``x0.75``) to hit ``bar_beats`` exactly while
   aligning note/rest boundaries to the meter's strong/compound subdivisions
   (e.g. beat 4 / ``1.5`` in ``6/8``), protecting tuplets/triplets and cross-bar
   ties, and checking internal note-level errors even when bar totals match.
2. **Tiered Song-Level Template Prior**: Distinguishes ``human_confirmed``
   (high-confidence) vs. ``auto_inferred`` (low-confidence) rhythmic templates,
   forbidding low-confidence templates from overriding high-confidence CV cues.
3. **Local CV Feature Verification**: When the source image is available and
   barlines align cleanly, inspects each note/rest slot in the bar for
   horizontal underlines, augmentation dots, prolongation dashes, and
   above/below octave dots.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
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

# Standard tuplet durations (triplets in quarter/eighth/half beats)
_TRIPLET_DURATIONS: tuple[float, ...] = (
    1.0 / 6.0,   # sixteenth triplet
    1.0 / 3.0,   # eighth triplet
    2.0 / 3.0,   # quarter triplet
    4.0 / 3.0,   # half triplet
)

# (multiplier, edit_cost, label)
_TRANSFORM_PRIORS: tuple[tuple[float, float, str], ...] = (
    (1.0, 0.0, "keep"),
    (0.5, 0.90, "recover_underline"),
    (1.5, 1.00, "recover_dot"),
    (0.75, 1.25, "recover_underline_and_dot"),
    (2.0, 1.30, "drop_underline"),
    (1.0 / 1.5, 1.40, "drop_dot"),
    (4.0 / 3.0, 0.95, "dot_to_dash"),
    (0.25, 1.70, "recover_double_underline"),
    (0.375, 1.85, "recover_double_underline_and_dot"),
)


@dataclass(frozen=True)
class NoteCVEvidence:
    """Visual rhythm and octave cues extracted from one note/rest slot."""

    underline_count: int = 0
    has_dot: bool = False
    dash_count: int = 0
    estimated_duration: float = 1.0
    confidence: float = 0.0
    octave_dots_above: int = 0
    octave_dots_below: int = 0
    octave_dot_confidence: float = 0.0


@dataclass(frozen=True)
class NoteDurationDiagnostic:
    """Per-event diagnostic produced during bar- and note-level validation."""

    index: int
    is_rest: bool
    raw_duration: float
    repaired_duration: float
    issue: str | None = None
    protected_tuplet: bool = False
    tie_role: str | None = None  # "start" | "stop" | "continue" | None
    confidence: float = 1.0

    @property
    def suspicious(self) -> bool:
        return self.issue is not None


@dataclass(frozen=True)
class BarRepairResult:
    """Outcome of validating and repairing one bar's note/rest durations."""

    durations: tuple[float, ...]
    method: str
    ambiguous: bool
    cost: float
    cv_used: bool = False
    bar_valid: bool = True
    internal_rhythm_error: bool = False
    requires_confirmation: bool = False
    scale_blocked: bool = False
    protected_tuplet_indices: tuple[int, ...] = ()
    note_diagnostics: tuple[NoteDurationDiagnostic, ...] = ()


class VerifiedRhythmLibrary:
    """Tiered frequency-indexed library of bar rhythms from the same score.

    Distinguishes ``human_confirmed`` templates (high trust) from
    ``auto_inferred`` templates (bars whose raw sum happened to equal
    ``bar_beats`` without human verification).
    """

    def __init__(
        self,
        verified_bars: Sequence[Sequence[float]] = (),
        *,
        human_confirmed_bars: Sequence[Sequence[float]] = (),
        auto_inferred_bars: Sequence[Sequence[float]] = (),
    ) -> None:
        self._auto_by_len: dict[int, Counter[tuple[int, ...]]] = {}
        self._human_by_len: dict[int, Counter[tuple[int, ...]]] = {}
        for bar in verified_bars:
            self.add(bar, tier="human_confirmed")
        for bar in human_confirmed_bars:
            self.add(bar, tier="human_confirmed")
        for bar in auto_inferred_bars:
            self.add(bar, tier="auto_inferred")

    def add(
        self,
        durations: Sequence[float],
        *,
        tier: str = "auto_inferred",
    ) -> None:
        if not durations:
            return
        key = tuple(max(1, round(d / _UNIT)) for d in durations)
        target = self._human_by_len if tier == "human_confirmed" else self._auto_by_len
        target.setdefault(len(key), Counter())[key] += 1

    @property
    def templates(self) -> dict[int, Counter[tuple[int, ...]]]:
        merged: dict[int, Counter[tuple[int, ...]]] = {}
        for k, c in self._human_by_len.items():
            merged.setdefault(k, Counter()).update(c)
        for k, c in self._auto_by_len.items():
            merged.setdefault(k, Counter()).update(c)
        return merged

    def template_bonus_with_tier(
        self,
        durations_units: Sequence[int],
    ) -> tuple[float, str | None]:
        """Return ``(bonus, tier)`` where negative values reward matching templates."""
        key = tuple(durations_units)
        human_counter = self._human_by_len.get(len(key))
        if human_counter:
            freq = human_counter.get(key, 0)
            if freq > 0:
                return -1.25 * min(2.5, math.log1p(freq)), "human_confirmed"
        auto_counter = self._auto_by_len.get(len(key))
        if auto_counter:
            freq = auto_counter.get(key, 0)
            if freq > 0:
                return -0.35 * min(2.0, math.log1p(freq)), "auto_inferred"
        return 0.0, None

    def template_bonus(self, durations_units: Sequence[int]) -> float:
        bonus, _tier = self.template_bonus_with_tier(durations_units)
        return bonus


def _snap_duration(value: float) -> float | None:
    best: float | None = None
    best_diff = 0.04
    for candidate in _VALID_DURATIONS:
        diff = abs(value - candidate)
        if diff <= best_diff:
            best_diff = diff
            best = candidate
    return best


def _is_triplet_duration(value: float) -> bool:
    return any(abs(value - t) <= 0.025 for t in _TRIPLET_DURATIONS)


def is_valid_note_duration(duration: float, *, allow_tuplet: bool = True) -> bool:
    """Return True if duration matches a standard musical value or (optionally) a triplet."""
    if _snap_duration(duration) is not None:
        return True
    return bool(allow_tuplet and _is_triplet_duration(duration))


def detect_protected_tuplet_indices(
    raw_durations: Sequence[float],
    explicit_tuplet_indices: Sequence[int] | None = None,
) -> set[int]:
    """Identify indices belonging to triplets/tuplets that must not be normalized."""
    protected: set[int] = set(explicit_tuplet_indices or ())
    n = len(raw_durations)
    # Any note already carrying an unmistakable triplet duration (1/3, 2/3, 1/6, 4/3)
    for idx, dur in enumerate(raw_durations):
        if _is_triplet_duration(dur):
            protected.add(idx)

    # Also protect 3-note equal-sum groups summing to 0.5, 1.0, 2.0, 4.0
    i = 0
    while i + 2 < n:
        grp = raw_durations[i : i + 3]
        grp_sum = sum(grp)
        if any(abs(grp_sum - target) <= 0.03 for target in (0.5, 1.0, 2.0, 4.0)):
            if all(_is_triplet_duration(d) for d in grp):
                protected.update((i, i + 1, i + 2))
                i += 3
                continue
        i += 1
    return protected


def _is_compound_68(time_sig: TimeSignature) -> bool:
    return time_sig.numerator == 6 and time_sig.denominator == 8


def _boundary_score(
    start_units: int,
    end_units: int,
    bar_units: int,
    time_sig: TimeSignature,
) -> float:
    """Metric-grid alignment cost for a note/rest spanning ``[start_units, end_units)``."""
    cost = 0.0
    if _is_compound_68(time_sig) and bar_units == 24:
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
    *,
    is_rest: bool = False,
    tie_role: str | None = None,
) -> list[tuple[int, float]]:
    """Return ``[(units, cost), ...]`` for one note/rest."""
    by_units: dict[int, float] = {}
    for mult, base_cost, label in _TRANSFORM_PRIORS:
        candidate = _snap_duration(raw_dur * mult)
        if candidate is None or candidate > bar_beats + _EPS:
            continue
        units = max(1, round(candidate / _UNIT))
        cost = base_cost
        # Rests rarely gain dots from misread underlines, slightly higher prior cost for dot changes
        if is_rest and "dot" in label:
            cost += 0.20
        # Cross-bar tied notes at bar edges should prefer keeping duration unless CV disagrees
        if tie_role in {"start", "stop", "continue"} and mult != 1.0:
            cost += 0.30
        if cv_note is not None and cv_note.confidence >= 0.35:
            cv_units = max(1, round(cv_note.estimated_duration / _UNIT))
            if units == cv_units:
                cost -= 0.75 * cv_note.confidence
            elif mult == 1.0:
                cost += 0.55 * cv_note.confidence
        prev = by_units.get(units)
        if prev is None or cost < prev:
            by_units[units] = cost

    if not by_units:
        fallback_units = max(1, min(round(bar_beats / _UNIT), round(raw_dur / _UNIT)))
        by_units[fallback_units] = 0.0
    return sorted(by_units.items(), key=lambda item: (item[1], item[0]))


def _validate_note_level_when_total_matches(
    raw_durations: Sequence[float],
    time_sig: TimeSignature,
    target_beats: float,
    *,
    is_rests: Sequence[bool],
    tie_roles: Sequence[str | None],
    protected_tuplets: set[int],
    cv_evidence: Sequence[NoteCVEvidence] | None,
    template_library: VerifiedRhythmLibrary | None,
) -> tuple[bool, list[NoteDurationDiagnostic], tuple[float, ...] | None, str | None]:
    """Validate individual notes/rests even when ``sum(raw_durations) == target_beats``.

    Detects:
    - Invalid / non-standard durations (not snapped to valid musical grid and not protected tuplets)
    - High-confidence CV mismatch on individual notes/rests
    - Rest duration anomalies (e.g. rest crossing compound/half-bar boundary)
    - Internal rhythm errors where swapping/transforming two or more notes preserves
      ``target_beats`` while resolving CV or severe metric-grid conflicts.
    """
    n = len(raw_durations)
    cv_aligned = cv_evidence is not None and len(cv_evidence) == n
    issues_by_idx: dict[int, str] = {}

    cursor = 0.0
    for idx, dur in enumerate(raw_durations):
        if idx in protected_tuplets:
            cursor += dur
            continue
        snapped = _snap_duration(dur)
        if snapped is None:
            issues_by_idx[idx] = "invalid_note_duration" if not is_rests[idx] else "invalid_rest_duration"
        elif is_rests[idx]:
            # Flag rests that awkwardly straddle strong compound/half-bar boundaries
            if _is_compound_68(time_sig) and cursor < 1.5 - _EPS and cursor + dur > 1.5 + _EPS and not (cursor < _EPS and dur >= 3.0 - _EPS):
                issues_by_idx[idx] = "rest_crosses_compound_beat"
            elif time_sig.numerator == 4 and time_sig.denominator == 4 and cursor < 2.0 - _EPS and cursor + dur > 2.0 + _EPS and not (cursor < _EPS and dur >= 4.0 - _EPS):
                issues_by_idx[idx] = "rest_crosses_half_bar"

        if cv_aligned:
            cv_n = cv_evidence[idx]
            if cv_n.confidence >= 0.60 and abs(cv_n.estimated_duration - dur) >= 0.24:
                issues_by_idx[idx] = "cv_duration_mismatch"
        cursor += dur

    internal_error = bool(issues_by_idx)
    repaired_tuple: tuple[float, ...] | None = None
    repaired_method: str | None = None

    # If internal errors exist and no protected tuplets block integer-unit DP, check
    # if a valid permutation/repair exists that resolves CV/metric conflicts.
    if internal_error and not protected_tuplets:
        bar_units = max(1, round(target_beats / _UNIT))
        raw_units = tuple(max(1, round(d / _UNIT)) for d in raw_durations)
        if sum(raw_units) == bar_units:
            cands = [
                _note_candidates(
                    raw_durations[i],
                    target_beats,
                    cv_evidence[i] if cv_aligned else None,
                    is_rest=is_rests[i],
                    tie_role=tie_roles[i],
                )
                for i in range(n)
            ]
            states: dict[int, list[tuple[float, tuple[int, ...]]]] = {0: [(0.0, ())]}
            for idx in range(n):
                next_states: dict[int, list[tuple[float, tuple[int, ...]]]] = {}
                remaining = n - 1 - idx
                for cur_u, paths in states.items():
                    for dur_u, step_cost in cands[idx]:
                        nxt_u = cur_u + dur_u
                        if nxt_u + remaining > bar_units:
                            continue
                        if idx == n - 1 and nxt_u != bar_units:
                            continue
                        m_cost = _boundary_score(cur_u, nxt_u, bar_units, time_sig)
                        bucket = next_states.setdefault(nxt_u, [])
                        for base_c, path in paths:
                            bucket.append((base_c + step_cost + m_cost, (*path, dur_u)))
                states = {
                    u: sorted(b, key=lambda x: x[0])[:6] for u, b in next_states.items()
                }
                if not states:
                    break
            sols = states.get(bar_units, [])
            if sols:
                raw_sol_cost = sum(
                    _boundary_score(sum(raw_units[:i]), sum(raw_units[: i + 1]), bar_units, time_sig)
                    for i in range(n)
                )
                if cv_aligned:
                    for i in range(n):
                        cv_n = cv_evidence[i]
                        if cv_n.confidence >= 0.35:
                            cv_u = max(1, round(cv_n.estimated_duration / _UNIT))
                            if raw_units[i] == cv_u:
                                raw_sol_cost -= 0.75 * cv_n.confidence
                            else:
                                raw_sol_cost += 0.55 * cv_n.confidence
                best_cost, best_path = sols[0]
                if best_path != raw_units and best_cost < raw_sol_cost - 0.15:
                    # Ensure low-confidence auto_inferred template does not override high-conf CV
                    allow_fix = True
                    if cv_aligned:
                        for i in range(n):
                            if cv_evidence[i].confidence >= 0.70:
                                cv_u = max(1, round(cv_evidence[i].estimated_duration / _UNIT))
                                if raw_units[i] == cv_u and best_path[i] != cv_u:
                                    allow_fix = False
                                    break
                    if allow_fix:
                        repaired_tuple = tuple(round(u * _UNIT, 6) for u in best_path)
                        repaired_method = "internal_cv_repair" if cv_aligned else "internal_metric_repair"

    final_durs = repaired_tuple if repaired_tuple is not None else tuple(float(d) for d in raw_durations)
    diagnostics = [
        NoteDurationDiagnostic(
            index=i,
            is_rest=is_rests[i],
            raw_duration=float(raw_durations[i]),
            repaired_duration=float(final_durs[i]),
            issue=issues_by_idx.get(i),
            protected_tuplet=i in protected_tuplets,
            tie_role=tie_roles[i],
            confidence=(cv_evidence[i].confidence if cv_aligned else (0.5 if i in issues_by_idx else 0.95)),
        )
        for i in range(n)
    ]
    return internal_error, diagnostics, repaired_tuple, repaired_method


def repair_bar_durations(
    raw_durations: Sequence[float],
    time_sig: TimeSignature,
    *,
    bar_beats: float | None = None,
    template_library: VerifiedRhythmLibrary | None = None,
    cv_evidence: Sequence[NoteCVEvidence] | None = None,
    is_rests: Sequence[bool] | None = None,
    tie_starts: Sequence[bool] | None = None,
    tie_continues: Sequence[bool] | None = None,
    explicit_tuplet_indices: Sequence[int] | None = None,
    allow_proportional_fallback: bool = False,
    top_k: int = 6,
) -> BarRepairResult:
    """Validate and repair a bar's note/rest durations without silent scaling."""
    target_beats = float(bar_beats if bar_beats is not None else time_sig.bar_beats)
    n = len(raw_durations)
    if n == 0:
        return BarRepairResult(durations=(), method="empty", ambiguous=False, cost=0.0)

    rest_flags = tuple(bool(r) for r in is_rests) if is_rests and len(is_rests) == n else (False,) * n
    tie_roles: list[str | None] = []
    for i in range(n):
        has_start = bool(tie_starts[i]) if tie_starts and len(tie_starts) == n else False
        has_stop = bool(tie_continues[i]) if tie_continues and len(tie_continues) == n else False
        if has_start and has_stop:
            tie_roles.append("continue")
        elif has_start:
            tie_roles.append("start")
        elif has_stop:
            tie_roles.append("stop")
        else:
            tie_roles.append(None)

    protected_tuplets = detect_protected_tuplet_indices(raw_durations, explicit_tuplet_indices)
    total_raw = sum(raw_durations)
    bar_total_valid = abs(total_raw - target_beats) <= 0.05
    cv_aligned = cv_evidence is not None and len(cv_evidence) == n

    # 1. Even when bar total matches target_beats, run note-level & rest-level validation.
    if bar_total_valid:
        internal_err, diagnostics, internal_repaired, internal_method = (
            _validate_note_level_when_total_matches(
                raw_durations,
                time_sig,
                target_beats,
                is_rests=rest_flags,
                tie_roles=tie_roles,
                protected_tuplets=protected_tuplets,
                cv_evidence=cv_evidence,
                template_library=template_library,
            )
        )
        if internal_repaired is not None and internal_method is not None:
            return BarRepairResult(
                durations=internal_repaired,
                method=internal_method,
                ambiguous=False,
                cost=0.1,
                cv_used=cv_aligned,
                bar_valid=True,
                internal_rhythm_error=True,
                requires_confirmation=True,
                protected_tuplet_indices=tuple(sorted(protected_tuplets)),
                note_diagnostics=tuple(diagnostics),
            )
        return BarRepairResult(
            durations=tuple(float(d) for d in raw_durations),
            method="tuplet_protected" if protected_tuplets else ("internal_rhythm_warning" if internal_err else "already_valid"),
            ambiguous=internal_err,
            cost=0.0,
            cv_used=cv_aligned,
            bar_valid=True,
            internal_rhythm_error=internal_err,
            requires_confirmation=internal_err,
            protected_tuplet_indices=tuple(sorted(protected_tuplets)),
            note_diagnostics=tuple(diagnostics),
        )

    # 2. If the bar contains protected tuplets, freeze tuplet notes and repair only non-tuplet notes.
    if protected_tuplets:
        non_tuplet_indices = [i for i in range(n) if i not in protected_tuplets]
        tuplet_sum = sum(raw_durations[i] for i in protected_tuplets)
        remaining_beats = target_beats - tuplet_sum
        if non_tuplet_indices and remaining_beats > _EPS:
            sub_res = repair_bar_durations(
                [raw_durations[i] for i in non_tuplet_indices],
                time_sig,
                bar_beats=remaining_beats,
                template_library=None,
                cv_evidence=([cv_evidence[i] for i in non_tuplet_indices] if cv_aligned else None),
                is_rests=[rest_flags[i] for i in non_tuplet_indices],
                tie_starts=([tie_starts[i] for i in non_tuplet_indices] if tie_starts and len(tie_starts) == n else None),
                tie_continues=([tie_continues[i] for i in non_tuplet_indices] if tie_continues and len(tie_continues) == n else None),
                explicit_tuplet_indices=(),
                allow_proportional_fallback=False,
                top_k=top_k,
            )
            if not sub_res.scale_blocked and abs(sum(sub_res.durations) - remaining_beats) <= 0.05:
                merged = list(float(d) for d in raw_durations)
                for sub_pos, orig_idx in enumerate(non_tuplet_indices):
                    merged[orig_idx] = sub_res.durations[sub_pos]
                diagnostics = tuple(
                    NoteDurationDiagnostic(
                        index=i,
                        is_rest=rest_flags[i],
                        raw_duration=float(raw_durations[i]),
                        repaired_duration=merged[i],
                        issue=(
                            "repaired_duration"
                            if i not in protected_tuplets and abs(merged[i] - raw_durations[i]) > 1e-4
                            else None
                        ),
                        protected_tuplet=i in protected_tuplets,
                        tie_role=tie_roles[i],
                        confidence=cv_evidence[i].confidence if cv_aligned else 0.85,
                    )
                    for i in range(n)
                )
                return BarRepairResult(
                    durations=tuple(merged),
                    method="tuplet_protected_repair",
                    ambiguous=sub_res.ambiguous,
                    cost=sub_res.cost,
                    cv_used=cv_aligned,
                    bar_valid=False,
                    internal_rhythm_error=False,
                    requires_confirmation=sub_res.ambiguous,
                    scale_blocked=False,
                    protected_tuplet_indices=tuple(sorted(protected_tuplets)),
                    note_diagnostics=diagnostics,
                )

        diagnostics = tuple(
            NoteDurationDiagnostic(
                index=i,
                is_rest=rest_flags[i],
                raw_duration=float(raw_durations[i]),
                repaired_duration=float(raw_durations[i]),
                issue="tuplet_preserved_bar_mismatch" if i in protected_tuplets else "bar_total_mismatch",
                protected_tuplet=i in protected_tuplets,
                tie_role=tie_roles[i],
                confidence=cv_evidence[i].confidence if cv_aligned else 0.5,
            )
            for i in range(n)
        )
        return BarRepairResult(
            durations=tuple(float(d) for d in raw_durations),
            method="tuplet_protected_unresolved",
            ambiguous=True,
            cost=50.0,
            cv_used=cv_aligned,
            bar_valid=False,
            internal_rhythm_error=True,
            requires_confirmation=True,
            scale_blocked=True,
            protected_tuplet_indices=tuple(sorted(protected_tuplets)),
            note_diagnostics=diagnostics,
        )

    bar_units = max(1, round(target_beats / _UNIT))
    candidates_per_note = [
        _note_candidates(
            raw_durations[i],
            target_beats,
            cv_evidence[i] if cv_aligned else None,
            is_rest=rest_flags[i],
            tie_role=tie_roles[i],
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
        states = {
            u: sorted(bucket, key=lambda item: item[0])[:top_k]
            for u, bucket in next_states.items()
        }
        if not states:
            break

    solutions = states.get(bar_units, [])
    if not solutions:
        if not allow_proportional_fallback:
            diagnostics = tuple(
                NoteDurationDiagnostic(
                    index=i,
                    is_rest=rest_flags[i],
                    raw_duration=float(raw_durations[i]),
                    repaired_duration=float(raw_durations[i]),
                    issue="unresolved_bar_duration",
                    protected_tuplet=False,
                    tie_role=tie_roles[i],
                    confidence=cv_evidence[i].confidence if cv_aligned else 0.4,
                )
                for i in range(n)
            )
            return BarRepairResult(
                durations=tuple(float(d) for d in raw_durations),
                method="unresolved_no_scaling",
                ambiguous=True,
                cost=99.0,
                cv_used=cv_aligned,
                bar_valid=False,
                internal_rhythm_error=True,
                requires_confirmation=True,
                scale_blocked=True,
                note_diagnostics=diagnostics,
            )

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
            bar_valid=False,
            internal_rhythm_error=True,
            requires_confirmation=True,
        )

    # Apply Layer 2 tiered template prior while protecting high-confidence CV cues
    rescored: list[tuple[float, tuple[int, ...], bool]] = []
    for cost, path in solutions:
        bonus = 0.0
        tier = None
        if template_library is not None:
            bonus, tier = template_library.template_bonus_with_tier(path)
        # Never allow low-confidence auto_inferred templates to override high-confidence CV evidence
        if tier == "auto_inferred" and cv_aligned:
            conflicts_high_cv = any(
                cv_evidence[i].confidence >= 0.70
                and path[i] != max(1, round(cv_evidence[i].estimated_duration / _UNIT))
                for i in range(n)
            )
            if conflicts_high_cv:
                bonus = 0.0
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

    repaired_durs = tuple(round(u * _UNIT, 6) for u in best_path)
    diagnostics = tuple(
        NoteDurationDiagnostic(
            index=i,
            is_rest=rest_flags[i],
            raw_duration=float(raw_durations[i]),
            repaired_duration=repaired_durs[i],
            issue=("repaired_duration" if abs(repaired_durs[i] - raw_durations[i]) > 1e-4 else None),
            protected_tuplet=False,
            tie_role=tie_roles[i],
            confidence=cv_evidence[i].confidence if cv_aligned else 0.75,
        )
        for i in range(n)
    )

    return BarRepairResult(
        durations=repaired_durs,
        method=method,
        ambiguous=ambiguous,
        cost=round(best_cost, 4),
        cv_used=cv_aligned,
        bar_valid=False,
        internal_rhythm_error=False,
        requires_confirmation=ambiguous,
        note_diagnostics=diagnostics,
    )


# ---------------------------------------------------------------------------
# Layer 3: Local CV feature extractor for Jianpu bars (underlines, dots, dashes, octave dots)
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
    """Extract per-note underline/dot/dash/octave-dot evidence per bar from the source image."""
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

    n_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(binary, 8)
    barline_boxes: list[tuple[int, int, int, int]] = []
    min_bh = max(16, int(h * 0.012))
    max_bh = max(70, int(h * 0.28))
    for i in range(1, n_labels):
        x, y, bw, bh, area = stats[i]
        if min_bh <= bh <= max_bh and bw <= max(5, int(bh * 0.22)) and area >= bh * 0.65:
            barline_boxes.append((int(x), int(y), int(bw), int(bh)))

    if len(barline_boxes) < 2:
        return {}

    median_bh = float(np.median([b[3] for b in barline_boxes]))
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

    melody_rows = [sorted(r, key=lambda b: b[0]) for r in row_clusters if len(r) >= 2]
    if not melody_rows:
        return {}

    cv_bars: list[tuple[int, int, int, int]] = []
    for row in melody_rows:
        y0 = max(0, min(b[1] for b in row) - int(median_bh * 0.55))
        y1 = min(h, max(b[1] + b[3] for b in row) + int(median_bh * 0.75))
        xs: list[int] = []
        for b in row:
            if not xs or b[0] - xs[-1] > median_bh * 0.8:
                xs.append(b[0])
        if len(xs) < 2:
            continue
        first_x = xs[0]
        if first_x > w * 0.14:
            left_margin = max(0, int(w * 0.03))
            left_slice = binary[y0:y1, left_margin:first_x - 3]
            if left_slice.size > 0 and int((left_slice > 0).sum()) > median_bh * 3:
                cv_bars.append((y0, y1, left_margin, first_x))
        for j in range(len(xs) - 1):
            cv_bars.append((y0, y1, xs[j] + 3, xs[j + 1] - 2))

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


def _count_small_dots(patch: object, dh: int) -> int:
    import cv2
    import numpy as np

    arr = np.asarray(patch)
    if arr.size == 0:
        return 0
    n_c, _l, c_stats, _ = cv2.connectedComponentsWithStats((arr > 0).astype(np.uint8), 8)
    dots = 0
    for c_idx in range(1, n_c):
        _cx, _cy, cw, ch, area = c_stats[c_idx]
        if 2 <= cw <= max(4, dh * 0.35) and 2 <= ch <= max(4, dh * 0.35) and area >= 3:
            dots += 1
    return min(2, dots)


def _analyze_bar_patch(
    patch: object,
    expected_notes: int,
    digit_height_est: float,
) -> list[NoteCVEvidence]:
    import cv2
    import numpy as np

    arr = np.asarray(patch)
    ph, pw = arr.shape
    row_ink = (arr > 0).sum(axis=1)
    if row_ink.max() == 0:
        return []

    # Locate actual digit boxes via connected components (ignoring thin underlines/dots)
    n_c, _l, c_stats, _ = cv2.connectedComponentsWithStats((arr > 0).astype(np.uint8), 8)
    raw_boxes: list[tuple[int, int, int, int]] = []
    min_dh = max(8, int(digit_height_est * 0.22))
    for c_idx in range(1, n_c):
        cx, cy, cw, ch, area = c_stats[c_idx]
        if ch >= min_dh and cw <= max(10, int(ch * 1.8)) and area >= 12:
            if ch <= 5 and cw >= ch * 2.5:
                continue
            raw_boxes.append((int(cx), int(cy), int(cw), int(ch)))

    raw_boxes.sort(key=lambda b: b[0])
    digit_boxes: list[tuple[int, int, int, int]] = []
    for cx, cy, cw, ch in raw_boxes:
        if digit_boxes and cx < digit_boxes[-1][0] + digit_boxes[-1][2] * 0.65:
            px, py, pw_b, ph_b = digit_boxes[-1]
            nx = min(px, cx)
            ny = min(py, cy)
            nx2 = max(px + pw_b, cx + cw)
            ny2 = max(py + ph_b, cy + ch)
            digit_boxes[-1] = (nx, ny, nx2 - nx, ny2 - ny)
        else:
            digit_boxes.append((cx, cy, cw, ch))

    # Do NOT fall back to equal-width slot division when digit localization mismatches
    if len(digit_boxes) != expected_notes:
        return []

    evidences: list[NoteCVEvidence] = []
    for cx, cy, cw, ch in digit_boxes:
        dh = max(6, ch)
        sx0 = max(0, cx - max(3, int(cw * 0.3)))
        sx1 = min(pw, cx + cw + max(3, int(cw * 0.3)))
        slot_w = max(1, sx1 - sx0)
        digit_top = cy
        digit_bot = cy + ch

        # 1. Underlines: horizontal ink rows directly below digit_bot
        under_y0 = min(ph, digit_bot)
        under_y1 = min(ph, digit_bot + max(6, int(digit_height_est * 0.55)))
        underline_count = 0
        last_under_row = under_y0
        if under_y1 > under_y0:
            under_patch = arr[under_y0:under_y1, sx0:sx1]
            row_cov = (under_patch > 0).sum(axis=1) / max(1, slot_w)
            line_rows = [int(r) for r in np.where(row_cov >= 0.42)[0]]
            grouped = _group_rows(line_rows, max_gap=1)
            underline_count = min(2, len(grouped))
            if grouped:
                last_under_row = under_y0 + grouped[-1][1] + 1

        # 2. Octave dots above digit_top and below underlines (or digit_bot)
        above_y0 = max(0, digit_top - max(6, int(digit_height_est * 0.55)))
        above_dots = _count_small_dots(arr[above_y0:digit_top, sx0:sx1], dh)
        below_y0 = min(ph, max(digit_bot, last_under_row))
        below_y1 = min(ph, below_y0 + max(6, int(digit_height_est * 0.55)))
        below_dots = _count_small_dots(arr[below_y0:below_y1, sx0:sx1], dh)
        octave_dot_conf = 0.72 if (above_dots > 0 or below_dots > 0) else 0.55

        # 3. Augmentation dot / dash to the right side of the digit
        right_x0 = min(pw, cx + cw)
        right_x1 = min(pw, right_x0 + max(14, int(cw * 1.8)))
        right_patch = arr[digit_top:digit_bot, right_x0:right_x1]
        has_dot = False
        dash_count = 0
        if right_patch.size > 0:
            n_c, _l, c_stats, _ = cv2.connectedComponentsWithStats((right_patch > 0).astype(np.uint8), 8)
            for c_idx in range(1, n_c):
                _cx, rcy, rcw, rch, area = c_stats[c_idx]
                if 2 <= rcw <= max(8.0, dh * 0.45) and 2 <= rch <= max(8.0, dh * 0.45) and area >= 3:
                    if dh * 0.25 <= rcy + rch / 2.0 <= dh * 0.85:
                        has_dot = True
                elif rcw >= dh * 0.35 and rch <= max(4, dh * 0.22):
                    if dh * 0.3 <= rcy + rch / 2.0 <= dh * 0.7:
                        dash_count += 1

        base = (1.0 + dash_count) / (2.0 ** underline_count)
        est = base * (1.5 if has_dot else 1.0)
        snapped = _snap_duration(est) or est
        conf = 0.62 if (underline_count > 0 or has_dot or dash_count > 0) else 0.50
        evidences.append(
            NoteCVEvidence(
                underline_count=underline_count,
                has_dot=has_dot,
                dash_count=dash_count,
                estimated_duration=snapped,
                confidence=conf,
                octave_dots_above=above_dots,
                octave_dots_below=below_dots,
                octave_dot_confidence=octave_dot_conf,
            )
        )
    return evidences
