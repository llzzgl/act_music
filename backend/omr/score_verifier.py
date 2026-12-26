"""Independent Score Verification & Correction Engine (ScoreVerifier)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.models.score_verification import (
    EvidenceSource,
    IssueCategory,
    IssueSeverity,
    ScoreVerificationReport,
    VerificationCandidate,
    VerificationIssue,
    VerificationSummary,
    VisualSymbolEvidence,
)
from backend.models.song_score import Measure, MusicNote, SongScore, with_measure_notes
from backend.omr.duration_validator import DurationValidator
from backend.omr.pitch_validator import PitchValidator
from backend.omr.rhythm_repair import VerifiedRhythmLibrary
from backend.omr.visual_validator import VisualValidator


class ScoreVerifier:
    """Coordinate Visual, Pitch, Duration, and Structure validators into a single report."""

    def __init__(
        self,
        *,
        visual_validator: VisualValidator | None = None,
        pitch_validator: PitchValidator | None = None,
        duration_validator: DurationValidator | None = None,
    ) -> None:
        self.visual_validator = visual_validator or VisualValidator()
        self.pitch_validator = pitch_validator or PitchValidator()
        self.duration_validator = duration_validator or DurationValidator()

    def verify(
        self,
        score: SongScore,
        *,
        image_path: str | Path | None = None,
        precomputed_visual_evidence: dict[tuple[int, int], VisualSymbolEvidence] | None = None,
        template_library: VerifiedRhythmLibrary | None = None,
        base_octave: int | None = None,
    ) -> ScoreVerificationReport:
        visual_ev = self.visual_validator.extract(
            score,
            image_path=image_path,
            precomputed_evidence=precomputed_visual_evidence,
        )

        pitch_issues = self.pitch_validator.validate(
            score,
            visual_ev,
            base_octave=base_octave,
        )
        duration_issues = self.duration_validator.validate(
            score,
            visual_ev,
            template_library=template_library,
        )
        structure_issues = self._check_structure(score)

        all_issues: list[VerificationIssue] = [
            *duration_issues,
            *pitch_issues,
            *structure_issues,
        ]
        all_issues.sort(
            key=lambda it: (
                it.bar_number,
                it.note_index if it.note_index is not None else -1,
                it.category.value,
            )
        )

        suspicious_note_keys = {
            (it.bar_number, it.note_index)
            for it in all_issues
            if it.note_index is not None
        }
        total_notes = len(score.notes)
        normal_notes = max(0, total_notes - len(suspicious_note_keys))

        summary = VerificationSummary(
            total_notes=total_notes,
            normal_notes=normal_notes,
            duration_issues=sum(1 for it in all_issues if it.category is IssueCategory.DURATION),
            pitch_issues=sum(1 for it in all_issues if it.category is IssueCategory.PITCH),
            octave_issues=sum(1 for it in all_issues if it.category is IssueCategory.OCTAVE),
            structure_issues=sum(1 for it in all_issues if it.category is IssueCategory.STRUCTURE),
            auto_fixable_count=sum(1 for it in all_issues if it.auto_applicable),
            high_confidence_count=sum(1 for it in all_issues if it.confidence >= 0.80),
        )

        visual_dict = {
            f"{bar}:{idx}": ev for (bar, idx), ev in sorted(visual_ev.items())
        }
        before_after = tuple(score.metadata.get("octave_fixes", []))

        return ScoreVerificationReport(
            score_id=score.song_id,
            source_type=str(score.metadata.get("source_type") or "jianpu"),
            engine=str(score.metadata.get("engine") or "unknown"),
            summary=summary,
            issues=tuple(all_issues),
            visual_evidence=visual_dict,
            before_after_diff=before_after,
            metadata={
                "total_bars": score.total_bars,
                "time_signature": str(score.time_signature),
                "key": score.key,
            },
        )

    def _check_structure(self, score: SongScore) -> list[VerificationIssue]:
        issues: list[VerificationIssue] = []

        # Pending pickup bars flagged by P0 multi-signal assessment
        for idx, pending in enumerate(score.metadata.get("pickup_candidates_pending", [])):
            if not isinstance(pending, dict):
                continue
            bar_no = int(pending.get("bar", 1))
            beats = float(pending.get("beats", 0.0))
            expected = float(pending.get("expected_beats", score.time_signature.bar_beats))
            reason = str(pending.get("reason", "incomplete_bar"))
            issues.append(
                VerificationIssue(
                    issue_id=f"str-pickup-b{bar_no}-{idx}",
                    bar_number=bar_no,
                    note_index=None,
                    note_start_beat=score.measures[bar_no - 1].start_beat
                    if 1 <= bar_no <= len(score.measures)
                    else 0.0,
                    category=IssueCategory.STRUCTURE,
                    severity=IssueSeverity.WARNING,
                    original_value=f"{beats:g} 拍",
                    suggested_value=f"{expected:g} 拍（或确认为弱起）",
                    candidates=(
                        VerificationCandidate(
                            value="confirm_pickup",
                            label="确认为弱起/不完整小节",
                            score=0.60,
                            confidence=0.60,
                            reason=reason,
                            evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                        ),
                        VerificationCandidate(
                            value="fill_to_bar_beats",
                            label=f"补全为 {expected:g} 拍完整小节",
                            score=0.55,
                            confidence=0.55,
                            reason="standard_bar_length",
                            evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                        ),
                    ),
                    reason=f"第 {bar_no} 小节拍数不足({beats:g}/{expected:g})且缺乏弱起证据({reason})",
                    evidence_sources=(EvidenceSource.METRIC_GRID.value,),
                    confidence=0.55,
                    auto_applicable=False,
                )
            )

        # Unmatched ties check
        tie_warnings: list[str] = []
        score.performance_notes(warnings=tie_warnings)
        for idx, tw in enumerate(tie_warnings):
            issues.append(
                VerificationIssue(
                    issue_id=f"str-tie-{idx}",
                    bar_number=1,
                    note_index=None,
                    note_start_beat=None,
                    category=IssueCategory.STRUCTURE,
                    severity=IssueSeverity.WARNING,
                    original_value="unmatched_tie",
                    suggested_value="verify_tie_pair",
                    candidates=(),
                    reason=tw,
                    evidence_sources=(EvidenceSource.MUSIC_THEORY.value,),
                    confidence=0.60,
                    auto_applicable=False,
                )
            )

        return issues


def _voice_key(item: Any) -> tuple[str, int, int]:
    return (item.part_id, int(item.staff_id), int(item.voice_id))


def apply_verification_decisions(
    score: SongScore,
    issues: list[VerificationIssue] | tuple[VerificationIssue, ...],
    *,
    selected_values: dict[str, Any] | None = None,
    shift_strategy: str = "contiguous",
) -> tuple[SongScore, list[dict[str, Any]]]:
    """Apply accepted/auto-fixable verification decisions without mutating original score.

    - Pitch/octave corrections modify ONLY ``pitch`` and never touch ``start_beat`` or ``duration``.
    - Duration corrections operate per voice ``(part_id, staff_id, voice_id)`` inside each bar,
      propagating shared-duration corrections to all chord tones in the same onset group.
    - ``shift_strategy`` controls how subsequent events move on duration edits:
      ``"contiguous"`` shifts contiguous/overlapping events inside the bar;
      ``"preserve_start"`` only updates durations without shifting ``start_beat``.
    """
    selected_values = selected_values or {}
    note_issues_by_bar_idx: dict[tuple[int, int], list[VerificationIssue]] = {}
    rest_issues_by_idx: dict[int, list[VerificationIssue]] = {}

    for issue in issues:
        if issue.issue_id not in selected_values and issue.status != "accepted":
            continue
        meta = issue.metadata or {}
        if meta.get("event_kind") == "rest" and meta.get("rest_index") is not None:
            rest_issues_by_idx.setdefault(int(meta["rest_index"]), []).append(issue)
        elif (
            issue.category is IssueCategory.DURATION
            and meta.get("shared_duration")
            and isinstance(meta.get("group_note_indices"), list)
            and meta["group_note_indices"]
        ):
            for grp_idx in meta["group_note_indices"]:
                note_issues_by_bar_idx.setdefault((issue.bar_number, int(grp_idx)), []).append(issue)
        elif issue.note_index is not None:
            note_issues_by_bar_idx.setdefault((issue.bar_number, issue.note_index), []).append(issue)

    if not note_issues_by_bar_idx and not rest_issues_by_idx:
        return score, []

    diff_records: list[dict[str, Any]] = []
    # Key note updates by (bar_number, note_index_in_measure) so it never depends on object id()
    note_updates: dict[tuple[int, int], MusicNote] = {}
    rest_updates: dict[int, Any] = {}
    duration_changes: dict[tuple[int, tuple[str, int, int]], list[tuple[float, float, float, float, tuple[str, Any]]]] = {}

    for measure in score.measures:
        bar_no = measure.measure_number
        for n_idx, note in enumerate(measure.notes):
            matched = note_issues_by_bar_idx.get((bar_no, n_idx), [])
            if not matched:
                continue
            new_pitch = note.pitch
            new_dur = note.duration
            for issue in matched:
                chosen = selected_values.get(issue.issue_id, issue.suggested_value)
                if issue.category in (IssueCategory.PITCH, IssueCategory.OCTAVE):
                    try:
                        cand_p = int(chosen)
                        if 0 <= cand_p <= 127 and cand_p != new_pitch:
                            diff_records.append(
                                {
                                    "issue_id": issue.issue_id,
                                    "bar": bar_no,
                                    "note_index": n_idx,
                                    "field": issue.category.value,
                                    "before": new_pitch,
                                    "after": cand_p,
                                    "reason": issue.reason,
                                    "confidence": issue.confidence,
                                }
                            )
                            new_pitch = cand_p
                    except (TypeError, ValueError):
                        pass
                elif issue.category is IssueCategory.DURATION:
                    try:
                        cand_d = float(chosen)
                        if cand_d > 0.05 and abs(cand_d - new_dur) > 1e-4:
                            diff_records.append(
                                {
                                    "issue_id": issue.issue_id,
                                    "bar": bar_no,
                                    "note_index": n_idx,
                                    "field": "duration",
                                    "before": round(new_dur, 4),
                                    "after": round(cand_d, 4),
                                    "reason": issue.reason,
                                    "confidence": issue.confidence,
                                }
                            )
                            new_dur = cand_d
                    except (TypeError, ValueError):
                        pass

            if new_pitch != note.pitch or abs(new_dur - note.duration) > 1e-6:
                note_key = (bar_no, n_idx)
                note_updates[note_key] = replace(note, pitch=new_pitch, duration=new_dur)
                if abs(new_dur - note.duration) > 1e-6:
                    vk = _voice_key(note)
                    duration_changes.setdefault((bar_no, vk), []).append(
                        (note.start_beat, note.end_beat, new_dur - note.duration, new_dur, ("note", note_key))
                    )

    for r_idx, rest in enumerate(score.rests):
        matched = rest_issues_by_idx.get(r_idx, [])
        if not matched:
            continue
        new_dur = rest.duration
        bar_no = next(
            (
                m.measure_number
                for m in score.measures
                if m.start_beat - 1e-4 <= rest.start_beat < m.end_beat - 1e-4
            ),
            1,
        )
        for issue in matched:
            if issue.category is IssueCategory.DURATION:
                chosen = selected_values.get(issue.issue_id, issue.suggested_value)
                try:
                    cand_d = float(chosen)
                    if cand_d > 0.05 and abs(cand_d - new_dur) > 1e-4:
                        diff_records.append(
                            {
                                "issue_id": issue.issue_id,
                                "bar": bar_no,
                                "note_index": None,
                                "rest_index": r_idx,
                                "field": "duration",
                                "before": round(new_dur, 4),
                                "after": round(cand_d, 4),
                                "reason": issue.reason,
                                "confidence": issue.confidence,
                            }
                        )
                        new_dur = cand_d
                except (TypeError, ValueError):
                    pass
        if abs(new_dur - rest.duration) > 1e-6:
            rest_updates[r_idx] = replace(rest, duration=new_dur)
            vk = _voice_key(rest)
            duration_changes.setdefault((bar_no, vk), []).append(
                (rest.start_beat, rest.end_beat, new_dur - rest.duration, new_dur, ("rest", r_idx))
            )

    if not diff_records:
        return score, []

    if duration_changes and shift_strategy != "preserve_start":
        for (bar_no, vk), changes in duration_changes.items():
            measure = score.measures[bar_no - 1]
            b0, b1 = measure.start_beat, measure.end_beat
            voice_bar_items: list[tuple[str, Any, float, float]] = []
            for n_idx, note in enumerate(measure.notes):
                if _voice_key(note) == vk:
                    note_key = (bar_no, n_idx)
                    cur = note_updates.get(note_key, note)
                    voice_bar_items.append(("note", note_key, note.start_beat, cur.duration))
            for r_idx, rest in enumerate(score.rests):
                if _voice_key(rest) == vk and b0 - 1e-4 <= rest.start_beat < b1 - 1e-4:
                    cur_r = rest_updates.get(r_idx, rest)
                    voice_bar_items.append(("rest", r_idx, rest.start_beat, cur_r.duration))

            voice_bar_items.sort(key=lambda it: it[2])
            changes.sort(key=lambda c: c[0])

            cumulative_delta = 0.0
            last_orig_end: float | None = None
            last_new_end: float | None = None
            delta_by_ref = {c[4]: c[2] for c in changes}

            idx = 0
            while idx < len(voice_bar_items):
                grp_orig_start = voice_bar_items[idx][2]
                grp: list[tuple[str, Any, float, float]] = []
                while idx < len(voice_bar_items) and abs(voice_bar_items[idx][2] - grp_orig_start) <= 1e-4:
                    grp.append(voice_bar_items[idx])
                    idx += 1

                shift = 0.0
                if last_orig_end is not None and last_new_end is not None:
                    is_contiguous = abs(grp_orig_start - last_orig_end) <= 1e-4
                    would_overlap = last_new_end > grp_orig_start + 1e-4
                    if is_contiguous or would_overlap:
                        shift = cumulative_delta
                    else:
                        cumulative_delta = 0.0

                new_start = max(b0, grp_orig_start + shift)
                grp_max_orig_end = grp_orig_start
                grp_max_new_end = new_start
                grp_delta = 0.0

                for kind, ref_id, orig_sb, cur_dur in grp:
                    if abs(shift) > 1e-6:
                        if kind == "note":
                            _b, _ni = ref_id
                            base_n = note_updates.get(ref_id, measure.notes[_ni])
                            note_updates[ref_id] = replace(base_n, start_beat=new_start)
                        else:
                            base_r = rest_updates.get(ref_id, score.rests[ref_id])
                            rest_updates[ref_id] = replace(base_r, start_beat=new_start)

                    ref_key = (kind, ref_id)
                    if ref_key in delta_by_ref:
                        grp_delta = delta_by_ref[ref_key]
                        orig_dur = cur_dur - grp_delta
                    else:
                        orig_dur = cur_dur
                    grp_max_orig_end = max(grp_max_orig_end, orig_sb + orig_dur)
                    grp_max_new_end = max(grp_max_new_end, new_start + cur_dur)

                cumulative_delta += grp_delta
                last_orig_end = grp_max_orig_end
                last_new_end = grp_max_new_end

    # Rebuild notes from measure.notes + note_updates so deserialized scores always update cleanly
    new_all_notes_list: list[MusicNote] = []
    for measure in score.measures:
        bar_no = measure.measure_number
        for n_idx, note in enumerate(measure.notes):
            new_all_notes_list.append(note_updates.get((bar_no, n_idx), note))
    new_all_notes = tuple(sorted(new_all_notes_list, key=lambda n: (n.start_beat, n.pitch, n.voice)))
    new_rests = tuple(rest_updates.get(idx, r) for idx, r in enumerate(score.rests))

    new_meta = {
        **score.metadata,
        "verification_diff": diff_records,
    }
    revised = replace(
        score,
        notes=new_all_notes,
        rests=new_rests,
        measures=with_measure_notes(score.measures, new_all_notes),
        metadata=new_meta,
    )
    revised.validate()
    return revised, diff_records
