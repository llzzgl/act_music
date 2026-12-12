"""Independent duration validator with Top-K candidates and Beam Search."""

from __future__ import annotations

import math
from typing import Any

from backend.models.score_verification import (
    EvidenceSource,
    IssueCategory,
    IssueSeverity,
    VerificationCandidate,
    VerificationIssue,
    VisualSymbolEvidence,
)
from backend.models.song_score import SongScore, TimeSignature
from backend.omr.rhythm_repair import (
    NoteCVEvidence,
    VerifiedRhythmLibrary,
    detect_protected_tuplet_indices,
    is_valid_note_duration,
)

_STANDARD_DURATIONS: tuple[float, ...] = (
    0.125,
    0.25,
    0.375,
    0.5,
    0.75,
    1.0,
    1.5,
    2.0,
    3.0,
    4.0,
)


class DurationValidator:
    """Validate note/rest durations, tuplets, ties, and bar constraints using Beam Search."""

    def __init__(self, *, beam_width: int = 12, top_k: int = 3) -> None:
        self.beam_width = max(4, int(beam_width))
        self.top_k = max(2, int(top_k))

    def validate(
        self,
        score: SongScore,
        visual_evidence: dict[tuple[int, int], VisualSymbolEvidence] | None = None,
        *,
        template_library: VerifiedRhythmLibrary | None = None,
    ) -> list[VerificationIssue]:
        visual_evidence = visual_evidence or {}
        if template_library is None:
            template_library = self._build_phrase_library(score)

        issues: list[VerificationIssue] = []
        pickup_bars = {
            int(p.get("bar", -1))
            for p in score.metadata.get("pickup_bars", [])
            if isinstance(p, dict)
        }
        pending_pickups = {
            int(p.get("bar", -1)): p
            for p in score.metadata.get("pickup_candidates_pending", [])
            if isinstance(p, dict)
        }

        for measure in score.measures:
            bar_no = measure.measure_number
            ts = measure.time_signature or score.time_signature
            target_beats = ts.bar_beats
            bar_notes = list(measure.notes)
            bar_rests = [
                r
                for r in score.rests
                if measure.start_beat - 1e-4 <= r.start_beat < measure.end_beat - 1e-4
            ]

            # Combine notes & rests in chronological order within bar
            events: list[tuple[str, int | None, float, float]] = []
            for n_idx, note in enumerate(bar_notes):
                events.append(("note", n_idx, note.start_beat, note.duration))
            for rest in bar_rests:
                events.append(("rest", None, rest.start_beat, rest.duration))
            events.sort(key=lambda item: item[2])

            if not events:
                continue

            raw_durs = [ev[3] for ev in events]
            protected_tuplets = detect_protected_tuplet_indices(raw_durs)

            # Check if bar is a confirmed pickup bar
            if bar_no in pickup_bars:
                continue

            total_dur = sum(raw_durs)
            is_sum_mismatch = abs(total_dur - target_beats) > 0.05

            # Per-note candidate generation
            per_event_candidates: list[list[VerificationCandidate]] = []
            suspicious_indices: list[int] = []

            for ev_idx, (kind, n_idx, _sb, dur) in enumerate(events):
                ev = visual_evidence.get((bar_no, n_idx)) if n_idx is not None else None
                is_tuplet = ev_idx in protected_tuplets
                cands = self._generate_note_candidates(
                    dur=dur,
                    kind=kind,
                    ev=ev,
                    is_tuplet=is_tuplet,
                )
                per_event_candidates.append(cands)

                valid_dur = is_valid_note_duration(dur, allow_tuplet=True)
                cv_mismatch = (
                    ev is not None
                    and ev.estimated_duration is not None
                    and ev.confidence >= 0.70
                    and abs(ev.estimated_duration - dur) > 0.08
                    and not is_tuplet
                )
                if not valid_dur or cv_mismatch:
                    suspicious_indices.append(ev_idx)

            # Run Beam Search if total mismatch OR internal suspicious events exist
            best_seq, seq_score = self._beam_search_bar_durations(
                raw_durs=raw_durs,
                per_event_candidates=per_event_candidates,
                target_beats=target_beats,
                protected_tuplets=protected_tuplets,
                template_library=template_library,
            )

            # Emit per-note issues for any event where best_seq differs or event is suspicious
            emitted_for_bar = False
            for ev_idx, (kind, n_idx, sb, dur) in enumerate(events):
                ev = visual_evidence.get((bar_no, n_idx)) if n_idx is not None else None
                suggested = best_seq[ev_idx]
                differs = abs(suggested - dur) > 0.03
                if not differs and ev_idx not in suspicious_indices:
                    continue

                emitted_for_bar = True
                cands = tuple(per_event_candidates[ev_idx][: self.top_k])
                ev_sources = [EvidenceSource.METRIC_GRID.value]
                if ev is not None and ev.estimated_duration is not None:
                    ev_sources.append(EvidenceSource.VISUAL_CV.value)
                if template_library is not None and template_library.templates:
                    ev_sources.append(EvidenceSource.PHRASE_SIMILARITY.value)

                conf = max(
                    (c.confidence for c in cands if abs(float(c.value) - suggested) < 1e-4),
                    default=0.65,
                )
                if bar_no in pending_pickups:
                    conf = min(conf, 0.55)

                reason_parts: list[str] = []
                if is_sum_mismatch:
                    reason_parts.append(f"小节总拍数({total_dur:g})与拍号({target_beats:g})不一致")
                if not is_valid_note_duration(dur, allow_tuplet=True):
                    reason_parts.append(f"{'休止符' if kind == 'rest' else '音符'}时值({dur:g})不符合标准节奏")
                if (
                    ev is not None
                    and ev.estimated_duration is not None
                    and abs(ev.estimated_duration - dur) > 0.08
                ):
                    reason_parts.append(
                        f"视觉特征估计时值({ev.estimated_duration:g})与当前值({dur:g})不一致"
                    )

                issues.append(
                    VerificationIssue(
                        issue_id=f"dur-b{bar_no}-e{ev_idx}",
                        bar_number=bar_no,
                        note_index=n_idx,
                        note_start_beat=sb,
                        category=IssueCategory.DURATION,
                        severity=IssueSeverity.ERROR if is_sum_mismatch else IssueSeverity.WARNING,
                        original_value=round(dur, 4),
                        suggested_value=round(suggested, 4),
                        candidates=cands,
                        reason="；".join(reason_parts) or "局部节奏序列 Beam Search 建议调整",
                        evidence_sources=tuple(dict.fromkeys(ev_sources)),
                        confidence=round(conf, 3),
                        auto_applicable=conf >= 0.80 and abs(sum(best_seq) - target_beats) <= 0.05,
                        bbox=ev.primary_bbox if ev else None,
                        metadata={
                            "event_kind": kind,
                            "beam_score": round(seq_score, 4),
                            "protected_tuplet": ev_idx in protected_tuplets,
                        },
                    )
                )

            # If bar total is wrong even though Beam Search couldn't resolve cleanly
            if is_sum_mismatch and not emitted_for_bar:
                issues.append(
                    VerificationIssue(
                        issue_id=f"dur-b{bar_no}-bar",
                        bar_number=bar_no,
                        note_index=0 if bar_notes else None,
                        note_start_beat=measure.start_beat,
                        category=IssueCategory.DURATION,
                        severity=IssueSeverity.ERROR,
                        original_value=round(total_dur, 4),
                        suggested_value=round(target_beats, 4),
                        candidates=(),
                        reason=f"小节总拍数({total_dur:g})与拍号({target_beats:g})不一致，需人工核对",
                        evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                        confidence=0.50,
                        auto_applicable=False,
                    )
                )

        return issues

    def _build_phrase_library(self, score: SongScore) -> VerifiedRhythmLibrary:
        bars: list[list[float]] = []
        for measure in score.measures:
            ts = measure.time_signature or score.time_signature
            durs = [n.duration for n in measure.notes]
            if durs and abs(sum(durs) - ts.bar_beats) <= 0.05:
                bars.append(durs)
        return VerifiedRhythmLibrary(auto_inferred_bars=bars)

    def _generate_note_candidates(
        self,
        *,
        dur: float,
        kind: str,
        ev: VisualSymbolEvidence | None,
        is_tuplet: bool,
    ) -> list[VerificationCandidate]:
        if is_tuplet:
            return [
                VerificationCandidate(
                    value=round(dur, 6),
                    label=f"保留特殊连音 {dur:.3f} 拍",
                    score=1.0,
                    confidence=0.95,
                    reason="protected_tuplet_structure",
                    evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                )
            ]

        raw_pool: dict[float, tuple[float, float, str, list[str]]] = {}
        # Original duration candidate
        raw_pool[round(dur, 4)] = (0.55, 0.65, "original_omr_duration", [EvidenceSource.METRIC_GRID.value])

        # Visual evidence candidate
        if ev is not None and ev.estimated_duration is not None:
            est = round(ev.estimated_duration, 4)
            raw_pool[est] = (
                0.70 + 0.25 * ev.confidence,
                min(0.95, ev.confidence),
                "visual_symbol_duration_match",
                [EvidenceSource.VISUAL_CV.value],
            )

        # Standard neighboring rhythmic perturbations (dot/underline/dash)
        for cand in (dur * 0.5, dur * 2.0, dur * 1.5, dur / 1.5, dur + 1.0, dur - 1.0):
            if cand <= 0.06:
                continue
            nearest = min(_STANDARD_DURATIONS, key=lambda s: abs(s - cand))
            if abs(nearest - cand) <= 0.08:
                key_v = round(nearest, 4)
                if key_v not in raw_pool:
                    dist = abs(math.log2(max(1e-4, nearest) / max(1e-4, dur)))
                    base_score = max(0.25, 0.72 - 0.18 * dist)
                    raw_pool[key_v] = (
                        base_score,
                        round(min(0.85, base_score), 3),
                        f"{kind}_rhythm_perturbation",
                        [EvidenceSource.METRIC_GRID.value],
                    )

        ranked = sorted(raw_pool.items(), key=lambda kv: -kv[1][0])
        return [
            VerificationCandidate(
                value=val,
                label=f"{val:g} 拍",
                score=sc,
                confidence=conf,
                reason=rsn,
                evidence_sources=tuple(srcs),
            )
            for val, (sc, conf, rsn, srcs) in ranked[: max(self.top_k, 4)]
        ]

    def _beam_search_bar_durations(
        self,
        *,
        raw_durs: list[float],
        per_event_candidates: list[list[VerificationCandidate]],
        target_beats: float,
        protected_tuplets: frozenset[int],
        template_library: VerifiedRhythmLibrary | None,
    ) -> tuple[list[float], float]:
        n = len(raw_durs)
        # Beams: (cumulative_score, running_sum, chosen_list)
        beams: list[tuple[float, float, list[float]]] = [(0.0, 0.0, [])]

        for idx in range(n):
            cands = per_event_candidates[idx]
            next_beams: list[tuple[float, float, list[float]]] = []
            for score_so_far, sum_so_far, seq in beams:
                for cand in cands:
                    val = float(cand.value)
                    new_sum = sum_so_far + val
                    if new_sum > target_beats + 0.5:
                        continue
                    step_score = cand.score
                    if idx in protected_tuplets and abs(val - raw_durs[idx]) < 1e-4:
                        step_score += 0.5
                    # Metric boundary bonus for landing on clean half/quarter beats
                    if abs(new_sum * 2.0 - round(new_sum * 2.0)) <= 1e-4:
                        step_score += 0.08
                    next_beams.append((score_so_far + step_score, new_sum, [*seq, val]))
            if not next_beams:
                return list(raw_durs), 0.0
            next_beams.sort(key=lambda b: -b[0])
            beams = next_beams[: self.beam_width]

        best_seq = list(raw_durs)
        best_total = -1e9
        for b_score, b_sum, seq in beams:
            bar_err = abs(b_sum - target_beats)
            if bar_err > 0.05:
                final_score = b_score - 5.0 * bar_err
            else:
                final_score = b_score + 1.0
            if template_library is not None and template_library.templates:
                seq_units = tuple(max(1, round(d / 0.125)) for d in seq)
                bonus, _tier = template_library.template_bonus_with_tier(seq_units)
                final_score += min(0.6, (-bonus) * 0.2)
            if final_score > best_total:
                best_total = final_score
                best_seq = seq
        return best_seq, best_total
