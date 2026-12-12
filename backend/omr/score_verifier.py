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


def apply_verification_decisions(
    score: SongScore,
    issues: list[VerificationIssue] | tuple[VerificationIssue, ...],
    *,
    selected_values: dict[str, Any] | None = None,
) -> tuple[SongScore, list[dict[str, Any]]]:
    """Apply accepted/auto-fixable verification decisions without mutating original score."""
    selected_values = selected_values or {}
    issue_by_bar_note: dict[tuple[int, int], list[VerificationIssue]] = {}
    for issue in issues:
        if issue.note_index is None:
            continue
        if issue.issue_id in selected_values or issue.status == "accepted":
            issue_by_bar_note.setdefault((issue.bar_number, issue.note_index), []).append(issue)

    if not issue_by_bar_note:
        return score, []

    diff_records: list[dict[str, Any]] = []
    new_measures: list[Measure] = []
    new_all_notes: list[MusicNote] = []
    running_beat = 0.0

    for measure in score.measures:
        bar_no = measure.measure_number
        cursor = running_beat
        updated_bar_notes: list[MusicNote] = []
        for n_idx, note in enumerate(measure.notes):
            new_pitch = note.pitch
            new_dur = note.duration
            for issue in issue_by_bar_note.get((bar_no, n_idx), []):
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

            updated_note = replace(note, pitch=new_pitch, start_beat=cursor, duration=new_dur)
            updated_bar_notes.append(updated_note)
            new_all_notes.append(updated_note)
            cursor += new_dur

        bar_dur = max(measure.duration, cursor - running_beat) if updated_bar_notes else measure.duration
        new_measures.append(
            replace(
                measure,
                start_beat=running_beat,
                duration=bar_dur,
                notes=tuple(updated_bar_notes),
            )
        )
        running_beat += bar_dur

    new_meta = {
        **score.metadata,
        "verification_diff": diff_records,
    }
    revised = replace(
        score,
        measures=tuple(new_measures),
        notes=tuple(new_all_notes),
        metadata=new_meta,
    )
    revised = replace(revised, measures=with_measure_notes(revised.measures, revised.notes))
    revised.validate()
    return revised, diff_records
