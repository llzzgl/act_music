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
from backend.models.song_score import MusicNote, Rest, SongScore, TieState, TimeSignature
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

_EPS = 1e-4


def _voice_key(item: MusicNote | Rest) -> tuple[str, int, int]:
    return (item.part_id, int(item.staff_id), int(item.voice_id))


def _interval_slice(start_beat: float, end_beat: float, b0: float, b1: float) -> float:
    return max(0.0, min(end_beat, b1) - max(start_beat, b0))


def _interval_union_length(intervals: list[tuple[float, float]]) -> float:
    """Compute |bigcup_i [s_i, e_i)| without double-counting overlapping intervals."""
    valid = sorted((s, e) for s, e in intervals if e - s > _EPS)
    if not valid:
        return 0.0
    total = 0.0
    cur_s, cur_e = valid[0]
    for s, e in valid[1:]:
        if s <= cur_e + _EPS:
            if e > cur_e:
                cur_e = e
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return total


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

        all_notes = list(score.all_notes)
        all_rests = list(score.rests)

        for measure in score.measures:
            bar_no = measure.measure_number
            ts = measure.time_signature or score.time_signature
            target_beats = ts.bar_beats
            b0 = measure.start_beat
            b1 = measure.end_beat

            if bar_no in pickup_bars:
                continue

            # Map measure.notes to their local index in measure.notes
            bar_notes = list(measure.notes)
            note_local_idx: dict[int, int] = {id(n): idx for idx, n in enumerate(bar_notes)}

            # Collect notes & rests overlapping [b0, b1) grouped by voice
            voices: dict[tuple[str, int, int], list[dict[str, Any]]] = {}

            # Notes starting inside this bar (editable in this bar)
            for n_idx, note in enumerate(bar_notes):
                vk = _voice_key(note)
                voices.setdefault(vk, []).append(
                    {
                        "kind": "note",
                        "note_index": n_idx,
                        "rest_index": None,
                        "start_beat": note.start_beat,
                        "end_beat": note.end_beat,
                        "duration": note.duration,
                        "slice_duration": _interval_slice(note.start_beat, note.end_beat, b0, b1),
                        "cross_bar": note.end_beat > b1 + _EPS or note.tie in (TieState.START, TieState.CONTINUE),
                        "carried_in": False,
                    }
                )

            # Notes starting in earlier bars and sustaining into [b0, b1)
            for note in all_notes:
                if id(note) in note_local_idx:
                    continue
                if note.start_beat < b0 - _EPS and note.end_beat > b0 + _EPS:
                    vk = _voice_key(note)
                    voices.setdefault(vk, []).append(
                        {
                            "kind": "note",
                            "note_index": None,
                            "rest_index": None,
                            "start_beat": note.start_beat,
                            "end_beat": note.end_beat,
                            "duration": note.duration,
                            "slice_duration": _interval_slice(note.start_beat, note.end_beat, b0, b1),
                            "cross_bar": True,
                            "carried_in": True,
                        }
                    )

            # Rests overlapping [b0, b1)
            for r_idx, rest in enumerate(all_rests):
                if rest.end_beat > b0 + _EPS and rest.start_beat < b1 - _EPS:
                    vk = _voice_key(rest)
                    voices.setdefault(vk, []).append(
                        {
                            "kind": "rest",
                            "note_index": None,
                            "rest_index": r_idx,
                            "start_beat": rest.start_beat,
                            "end_beat": rest.end_beat,
                            "duration": rest.duration,
                            "slice_duration": _interval_slice(rest.start_beat, rest.end_beat, b0, b1),
                            "cross_bar": rest.start_beat < b0 - _EPS or rest.end_beat > b1 + _EPS,
                            "carried_in": rest.start_beat < b0 - _EPS,
                        }
                    )

            if not voices:
                continue

            for vk, voice_events in sorted(voices.items()):
                voice_events.sort(key=lambda item: (item["start_beat"], 0 if item["kind"] == "note" else 1))
                self._validate_voice_in_bar(
                    issues=issues,
                    bar_no=bar_no,
                    b0=b0,
                    b1=b1,
                    ts=ts,
                    target_beats=target_beats,
                    voice_key=vk,
                    voice_events=voice_events,
                    visual_evidence=visual_evidence,
                    template_library=template_library,
                    pending_pickups=pending_pickups,
                )

        return issues

    def _validate_voice_in_bar(
        self,
        *,
        issues: list[VerificationIssue],
        bar_no: int,
        b0: float,
        b1: float,
        ts: TimeSignature,
        target_beats: float,
        voice_key: tuple[str, int, int],
        voice_events: list[dict[str, Any]],
        visual_evidence: dict[tuple[int, int], VisualSymbolEvidence],
        template_library: VerifiedRhythmLibrary | None,
        pending_pickups: dict[int, dict[str, Any]],
    ) -> None:
        voice_tag = f"{voice_key[0]}.{voice_key[1]}.{voice_key[2]}"

        # Separate interval-union metrics: sounded notes vs. full rhythm coverage (notes + rests)
        note_intervals = [
            (max(ev["start_beat"], b0), min(ev["end_beat"], b1))
            for ev in voice_events
            if ev["kind"] == "note"
        ]
        all_intervals = [
            (max(ev["start_beat"], b0), min(ev["end_beat"], b1))
            for ev in voice_events
        ]
        sounded_duration = _interval_union_length(note_intervals)
        covered_duration = _interval_union_length(all_intervals)
        bar_duration = float(target_beats)
        is_sum_mismatch = abs(covered_duration - bar_duration) > 0.05
        rhythm_completeness = "complete" if not is_sum_mismatch else (
            "overfull" if covered_duration > bar_duration + 0.05 else "incomplete"
        )
        occupied_beats = covered_duration

        # Group simultaneous onsets (e.g. chord tones in the same voice).
        # Only group events together when they genuinely share the same duration;
        # mixed-duration simultaneous onsets are kept separate and flagged without auto-merging.
        onset_groups: list[list[dict[str, Any]]] = []
        for ev in voice_events:
            eff_start = max(ev["start_beat"], b0)
            if onset_groups and abs(eff_start - max(onset_groups[-1][0]["start_beat"], b0)) <= _EPS:
                onset_groups[-1].append(ev)
            else:
                onset_groups.append([ev])

        carried_beats = 0.0
        editable_events: list[dict[str, Any]] = []
        for grp in onset_groups:
            grp_slice = max(item["slice_duration"] for item in grp)
            has_carried_or_cross = any(item["carried_in"] or item["cross_bar"] for item in grp)
            if has_carried_or_cross:
                carried_beats += grp_slice
                continue

            unique_durs = {round(float(item["duration"]), 4) for item in grp}
            if len(unique_durs) > 1:
                sub_by_dur: dict[float, list[dict[str, Any]]] = {}
                for item in grp:
                    sub_by_dur.setdefault(round(float(item["duration"]), 4), []).append(item)
                for sub_items in sub_by_dur.values():
                    primary = dict(sub_items[0])
                    primary["group_note_indices"] = [
                        it["note_index"]
                        for it in sub_items
                        if it["kind"] == "note" and it["note_index"] is not None
                    ]
                    primary["shared_duration"] = len(primary["group_note_indices"]) > 1
                    primary["mixed_onset_durations"] = True
                    editable_events.append(primary)
            else:
                primary = dict(grp[0])
                primary["group_note_indices"] = [
                    it["note_index"]
                    for it in grp
                    if it["kind"] == "note" and it["note_index"] is not None
                ]
                primary["shared_duration"] = len(primary["group_note_indices"]) > 1
                primary["mixed_onset_durations"] = False
                editable_events.append(primary)

        if not editable_events:
            return

        # Target beats remaining for the in-bar editable events
        remaining_target = max(0.0, bar_duration - carried_beats)
        raw_durs = [float(ev["duration"]) for ev in editable_events]
        protected_tuplets = detect_protected_tuplet_indices(raw_durs)

        per_event_candidates: list[list[VerificationCandidate]] = []
        suspicious_indices: list[int] = []

        for ev_idx, ev_item in enumerate(editable_events):
            n_idx = ev_item["note_index"]
            kind = ev_item["kind"]
            dur = float(ev_item["duration"])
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

        if not is_sum_mismatch and not suspicious_indices:
            return

        best_seq, seq_score, score_gap = self._beam_search_bar_durations(
            raw_durs=raw_durs,
            per_event_candidates=per_event_candidates,
            target_beats=remaining_target,
            protected_tuplets=protected_tuplets,
            template_library=template_library,
            time_signature=ts,
        )

        emitted_for_voice = False
        for ev_idx, ev_item in enumerate(editable_events):
            n_idx = ev_item["note_index"]
            r_idx = ev_item["rest_index"]
            kind = ev_item["kind"]
            sb = float(ev_item["start_beat"])
            dur = float(ev_item["duration"])
            ev = visual_evidence.get((bar_no, n_idx)) if n_idx is not None else None
            suggested = best_seq[ev_idx]
            differs = abs(suggested - dur) > 0.03
            if not differs and ev_idx not in suspicious_indices:
                continue

            emitted_for_voice = True
            cands = self._select_top_k_with_suggested(
                per_event_candidates[ev_idx],
                suggested=suggested,
                kind=kind,
            )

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
                reason_parts.append(
                    f"小节声部({voice_tag})实占拍数({occupied_beats:g})与拍号({target_beats:g})不一致"
                )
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

            mixed_onset = bool(ev_item.get("mixed_onset_durations"))
            close_score_ambiguity = score_gap < 0.15
            auto_ok = (
                conf >= 0.80
                and abs(sum(best_seq) - remaining_target) <= 0.05
                and not close_score_ambiguity
                and not mixed_onset
            )
            if mixed_onset:
                reason_parts.append("同一拍位存在不同时值音符（疑似复合节奏/声部重叠），不自动合并")
            event_id = (
                f"note:b{bar_no}:v{voice_tag}:i{n_idx}"
                if kind == "note"
                else f"rest:b{bar_no}:v{voice_tag}:r{r_idx}"
            )
            issue_id = (
                f"dur-b{bar_no}-v{voice_tag}-e{ev_idx}"
                if voice_tag != "P1.1.1"
                else f"dur-b{bar_no}-e{ev_idx}"
            )

            issues.append(
                VerificationIssue(
                    issue_id=issue_id,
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
                    auto_applicable=auto_ok,
                    bbox=ev.primary_bbox if ev else None,
                    metadata={
                        "event_id": event_id,
                        "event_kind": kind,
                        "rest_index": r_idx,
                        "voice_key": list(voice_key),
                        "group_note_indices": list(ev_item.get("group_note_indices") or []),
                        "shared_duration": bool(ev_item.get("shared_duration")),
                        "mixed_onset_durations": mixed_onset,
                        "occupied_duration": round(sounded_duration, 4),
                        "covered_duration": round(covered_duration, 4),
                        "bar_duration": round(bar_duration, 4),
                        "rhythm_completeness": rhythm_completeness,
                        "beam_score": round(seq_score, 4),
                        "beam_score_gap": round(score_gap, 4),
                        "protected_tuplet": ev_idx in protected_tuplets,
                    },
                )
            )

        if is_sum_mismatch and not emitted_for_voice:
            first_note_idx = next((e["note_index"] for e in editable_events if e["note_index"] is not None), None)
            issues.append(
                VerificationIssue(
                    issue_id=f"dur-b{bar_no}-v{voice_tag}-bar" if voice_tag != "P1.1.1" else f"dur-b{bar_no}-bar",
                    bar_number=bar_no,
                    note_index=first_note_idx,
                    note_start_beat=b0,
                    category=IssueCategory.DURATION,
                    severity=IssueSeverity.ERROR,
                    original_value=round(occupied_beats, 4),
                    suggested_value=round(target_beats, 4),
                    candidates=(),
                    reason=f"小节声部({voice_tag})实占拍数({occupied_beats:g})与拍号({target_beats:g})不一致，需人工核对",
                    evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                    confidence=0.50,
                    auto_applicable=False,
                    metadata={"voice_key": list(voice_key)},
                )
            )

    def _select_top_k_with_suggested(
        self,
        candidates: list[VerificationCandidate],
        *,
        suggested: float,
        kind: str,
    ) -> tuple[VerificationCandidate, ...]:
        top = list(candidates[: self.top_k])
        if any(abs(float(c.value) - suggested) < 1e-4 for c in top):
            return tuple(top)
        match = next(
            (c for c in candidates if abs(float(c.value) - suggested) < 1e-4),
            None,
        )
        if match is None:
            match = VerificationCandidate(
                value=round(suggested, 4),
                label=f"{round(suggested, 4):g} 拍",
                score=0.75,
                confidence=0.70,
                reason=f"{kind}_beam_search_selected",
                evidence_sources=(EvidenceSource.METRIC_GRID.value,),
            )
        if len(top) >= self.top_k:
            top[-1] = match
        else:
            top.append(match)
        return tuple(top)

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
        raw_pool[round(dur, 4)] = (0.55, 0.65, "original_omr_duration", [EvidenceSource.METRIC_GRID.value])

        if ev is not None and ev.estimated_duration is not None:
            est = round(ev.estimated_duration, 4)
            raw_pool[est] = (
                0.70 + 0.25 * ev.confidence,
                min(0.95, ev.confidence),
                "visual_symbol_duration_match",
                [EvidenceSource.VISUAL_CV.value],
            )

        # If current duration is non-standard, include the 2 closest standard durations
        if not is_valid_note_duration(dur, allow_tuplet=False):
            for std in sorted(_STANDARD_DURATIONS, key=lambda s: abs(s - dur))[:2]:
                key_v = round(std, 4)
                if key_v not in raw_pool:
                    dist = abs(math.log2(max(1e-4, std) / max(1e-4, dur)))
                    base_score = max(0.35, 0.78 - 0.18 * dist)
                    raw_pool[key_v] = (
                        base_score,
                        round(min(0.85, base_score), 3),
                        f"{kind}_nearest_standard_duration",
                        [EvidenceSource.METRIC_GRID.value],
                    )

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

    def _metric_boundary_bonus(self, beat_pos: float, ts: TimeSignature) -> float:
        is_compound = ts.denominator == 8 and ts.numerator % 3 == 0 and ts.numerator >= 6
        if is_compound:
            if abs((beat_pos / 1.5) - round(beat_pos / 1.5)) <= 1e-4:
                return 0.12
            if abs(beat_pos * 2.0 - round(beat_pos * 2.0)) <= 1e-4:
                return 0.04
            return 0.0
        if ts.numerator == 4 and abs(beat_pos - 2.0) <= 1e-4:
            return 0.12
        if abs(beat_pos - round(beat_pos)) <= 1e-4:
            return 0.10
        if abs(beat_pos * 2.0 - round(beat_pos * 2.0)) <= 1e-4:
            return 0.05
        return 0.0

    def _beam_search_bar_durations(
        self,
        *,
        raw_durs: list[float],
        per_event_candidates: list[list[VerificationCandidate]],
        target_beats: float,
        protected_tuplets: frozenset[int],
        template_library: VerifiedRhythmLibrary | None,
        time_signature: TimeSignature,
    ) -> tuple[list[float], float, float]:
        n = len(raw_durs)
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
                    step_score += self._metric_boundary_bonus(new_sum, time_signature)
                    next_beams.append((score_so_far + step_score, new_sum, [*seq, val]))
            if not next_beams:
                return list(raw_durs), 0.0, 1.0
            next_beams.sort(key=lambda b: -b[0])
            beams = next_beams[: self.beam_width]

        scored: list[tuple[float, list[float]]] = []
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
            scored.append((final_score, seq))

        scored.sort(key=lambda item: -item[0])
        best_total, best_seq = scored[0]
        runner_up = next(
            (sc for sc, seq in scored[1:] if any(abs(a - b) > 1e-4 for a, b in zip(seq, best_seq))),
            None,
        )
        score_gap = (best_total - runner_up) if runner_up is not None else 1.0
        return best_seq, best_total, score_gap
