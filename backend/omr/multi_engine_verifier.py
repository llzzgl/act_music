"""Multi-engine suspicious-bar secondary verification (Dolce/Staff + Gemini).

Only crops suspicious bars identified by ScoreVerifier, runs secondary
recognition on those local regions, aligns note sequences, and calibrates
confidence per engine rather than comparing raw scores directly.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.config.env import is_gemini_omr_enabled
from backend.models.score_verification import (
    EvidenceSource,
    IssueCategory,
    IssueSeverity,
    ScoreVerificationReport,
    VerificationCandidate,
    VerificationIssue,
    VisualSymbolEvidence,
)
from backend.models.song_score import MusicNote, SongScore

_CALIBRATED_ENGINE_WEIGHTS: dict[str, float] = {
    "dolce_jianpu": 0.90,
    "audiveris": 0.85,
    "gemini_jianpu": 0.78,
    "rule_based_jianpu": 0.58,
}


def calibrate_engine_confidence(engine: str, raw_confidence: float) -> float:
    """Calibrate raw engine confidence onto a shared [0, 1] reliability scale."""
    weight = _CALIBRATED_ENGINE_WEIGHTS.get(str(engine).lower(), 0.65)
    clamped = max(0.0, min(1.0, float(raw_confidence)))
    return round(min(0.98, clamped * weight + (1.0 - weight) * 0.15), 3)


def align_note_sequences(
    primary: list[MusicNote],
    secondary: list[MusicNote],
) -> list[tuple[MusicNote | None, MusicNote | None]]:
    """Align two note sequences using Needleman-Wunsch DP on (pitch, duration)."""
    n, m = len(primary), len(secondary)
    if n == 0:
        return [(None, s) for s in secondary]
    if m == 0:
        return [(p, None) for p in primary]

    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    back = [[""] * (m + 1) for _ in range(n + 1)]
    gap_penalty = -1.2

    for i in range(1, n + 1):
        dp[i][0] = i * gap_penalty
        back[i][0] = "up"
    for j in range(1, m + 1):
        dp[0][j] = j * gap_penalty
        back[0][j] = "left"

    for i in range(1, n + 1):
        pn = primary[i - 1]
        for j in range(1, m + 1):
            sn = secondary[j - 1]
            pitch_sim = 1.5 if pn.pitch == sn.pitch else (0.4 if pn.pitch % 12 == sn.pitch % 12 else -1.0)
            dur_sim = 0.8 if abs(pn.duration - sn.duration) <= 0.125 else -0.4
            diag = dp[i - 1][j - 1] + pitch_sim + dur_sim
            up = dp[i - 1][j] + gap_penalty
            left = dp[i][j - 1] + gap_penalty
            if diag >= up and diag >= left:
                dp[i][j] = diag
                back[i][j] = "diag"
            elif up >= left:
                dp[i][j] = up
                back[i][j] = "up"
            else:
                dp[i][j] = left
                back[i][j] = "left"

    aligned: list[tuple[MusicNote | None, MusicNote | None]] = []
    i, j = n, m
    while i > 0 or j > 0:
        move = back[i][j]
        if move == "diag":
            aligned.append((primary[i - 1], secondary[j - 1]))
            i -= 1
            j -= 1
        elif move == "up":
            aligned.append((primary[i - 1], None))
            i -= 1
        else:
            aligned.append((None, secondary[j - 1]))
            j -= 1
    aligned.reverse()
    return aligned


class MultiEngineVerifier:
    """Optional secondary verification on cropped suspicious bars."""

    def __init__(
        self,
        *,
        secondary_recognizer: Callable[[Path], SongScore | None] | None = None,
    ) -> None:
        self._secondary_recognizer = secondary_recognizer

    def verify_suspicious_bars(
        self,
        score: SongScore,
        report: ScoreVerificationReport,
        *,
        image_path: str | Path | None = None,
        enabled: bool = True,
        max_bars: int = 6,
    ) -> ScoreVerificationReport:
        if not enabled or not report.issues or image_path is None:
            return report

        img_file = Path(image_path)
        if not img_file.is_file():
            return report

        if self._secondary_recognizer is None and not is_gemini_omr_enabled():
            return replace(
                report,
                metadata={
                    **report.metadata,
                    "secondary_verification": {"enabled": False, "reason": "gemini_omr_disabled"},
                },
            )

        suspicious_bars = sorted({it.bar_number for it in report.issues})[:max_bars]
        if not suspicious_bars:
            return report

        cropped_by_bar = self._crop_bars(score, report, img_file, suspicious_bars)
        if not cropped_by_bar:
            return report

        primary_engine = str(score.metadata.get("engine") or "dolce_jianpu")
        extra_issues: list[VerificationIssue] = []
        updated_issues = list(report.issues)
        bars_checked = 0

        for bar_no, crop_path in cropped_by_bar.items():
            sec_score = self._run_secondary(crop_path)
            if sec_score is None or not sec_score.notes:
                continue
            bars_checked += 1
            measure = score.measures[bar_no - 1] if 1 <= bar_no <= len(score.measures) else None
            if measure is None:
                continue

            aligned = align_note_sequences(list(measure.notes), list(sec_score.notes))
            for n_idx, (p_note, s_note) in enumerate(aligned):
                if p_note is None or s_note is None:
                    continue
                ev_key = f"{bar_no}:{n_idx}"
                vis_ev: VisualSymbolEvidence | None = report.visual_evidence.get(ev_key)
                primary_conf = calibrate_engine_confidence(primary_engine, 0.85)
                secondary_conf = calibrate_engine_confidence("gemini_jianpu", 0.82)

                # Disagreement on pitch/octave or duration
                if p_note.pitch != s_note.pitch:
                    is_oct = (p_note.pitch % 12) == (s_note.pitch % 12)
                    cat = IssueCategory.OCTAVE if is_oct else IssueCategory.PITCH
                    vis_conf = vis_ev.confidence if vis_ev is not None else 0.0
                    combined_conf = round(min(0.95, 0.55 * secondary_conf + 0.45 * max(0.4, vis_conf)), 3)
                    cand = VerificationCandidate(
                        value=s_note.pitch,
                        label=f"二次识别建议 MIDI {s_note.pitch}",
                        score=secondary_conf,
                        confidence=combined_conf,
                        reason="multi_engine_secondary_disagreement",
                        evidence_sources=(EvidenceSource.MULTI_ENGINE.value,),
                    )
                    self._merge_or_append_issue(
                        updated_issues,
                        extra_issues,
                        bar_no=bar_no,
                        note_idx=n_idx,
                        note=p_note,
                        category=cat,
                        original=p_note.pitch,
                        suggested=s_note.pitch,
                        candidate=cand,
                        confidence=combined_conf,
                        vis_ev=vis_ev,
                        auto_ok=combined_conf >= 0.82 and primary_conf <= secondary_conf + 0.05 and vis_conf >= 0.70,
                        reason=f"局部二次识别(Gemini)与主引擎({primary_engine})音高不一致",
                    )

                if abs(p_note.duration - s_note.duration) > 0.08:
                    vis_supports_sec = (
                        vis_ev is not None
                        and vis_ev.estimated_duration is not None
                        and abs(vis_ev.estimated_duration - s_note.duration) <= 0.08
                    )
                    combined_conf = round(
                        min(0.95, secondary_conf + (0.12 if vis_supports_sec else -0.10)),
                        3,
                    )
                    cand = VerificationCandidate(
                        value=round(s_note.duration, 4),
                        label=f"二次识别建议 {s_note.duration:g} 拍",
                        score=secondary_conf,
                        confidence=combined_conf,
                        reason="multi_engine_duration_disagreement",
                        evidence_sources=(EvidenceSource.MULTI_ENGINE.value,),
                    )
                    self._merge_or_append_issue(
                        updated_issues,
                        extra_issues,
                        bar_no=bar_no,
                        note_idx=n_idx,
                        note=p_note,
                        category=IssueCategory.DURATION,
                        original=round(p_note.duration, 4),
                        suggested=round(s_note.duration, 4),
                        candidate=cand,
                        confidence=combined_conf,
                        vis_ev=vis_ev,
                        auto_ok=vis_supports_sec and combined_conf >= 0.82,
                        reason=f"局部二次识别(Gemini)时值 {s_note.duration:g} 拍与主引擎 {p_note.duration:g} 拍不一致",
                    )

        merged_all = [*updated_issues, *extra_issues]
        merged_all.sort(
            key=lambda it: (
                it.bar_number,
                it.note_index if it.note_index is not None else -1,
                it.category.value,
            )
        )
        return replace(
            report,
            issues=tuple(merged_all),
            metadata={
                **report.metadata,
                "secondary_verification": {
                    "enabled": True,
                    "bars_checked": bars_checked,
                    "suspicious_bars": suspicious_bars,
                },
            },
        )

    def _merge_or_append_issue(
        self,
        existing: list[VerificationIssue],
        extra: list[VerificationIssue],
        *,
        bar_no: int,
        note_idx: int,
        note: MusicNote,
        category: IssueCategory,
        original: Any,
        suggested: Any,
        candidate: VerificationCandidate,
        confidence: float,
        vis_ev: VisualSymbolEvidence | None,
        auto_ok: bool,
        reason: str,
    ) -> None:
        for i, item in enumerate(existing):
            if (
                item.bar_number == bar_no
                and item.note_index == note_idx
                and item.category is category
            ):
                existing[i] = replace(
                    item,
                    candidates=(candidate, *item.candidates)[:4],
                    evidence_sources=tuple(
                        dict.fromkeys((*item.evidence_sources, EvidenceSource.MULTI_ENGINE.value))
                    ),
                    confidence=max(item.confidence, confidence),
                    auto_applicable=item.auto_applicable or auto_ok,
                )
                return

        extra.append(
            VerificationIssue(
                issue_id=f"me-{category.value}-b{bar_no}-n{note_idx}",
                bar_number=bar_no,
                note_index=note_idx,
                note_start_beat=note.start_beat,
                category=category,
                severity=IssueSeverity.WARNING,
                original_value=original,
                suggested_value=suggested,
                candidates=(candidate,),
                reason=reason,
                evidence_sources=(EvidenceSource.MULTI_ENGINE.value,),
                confidence=confidence,
                auto_applicable=auto_ok,
                bbox=vis_ev.primary_bbox if vis_ev else None,
            )
        )

    def _crop_bars(
        self,
        score: SongScore,
        report: ScoreVerificationReport,
        image_path: Path,
        bar_numbers: list[int],
    ) -> dict[int, Path]:
        try:
            import cv2  # type: ignore
        except Exception:
            return {}
        img = cv2.imread(str(image_path))
        if img is None:
            return {}
        h, w = img.shape[:2]
        tmp_dir = Path(tempfile.mkdtemp(prefix="multi_engine_crop_"))
        crops: dict[int, Path] = {}
        total_bars = max(1, len(score.measures))
        for bar_no in bar_numbers:
            # Prefer visual evidence bounding boxes for this bar if available
            bar_boxes = [
                ev.primary_bbox
                for key, ev in report.visual_evidence.items()
                if key.startswith(f"{bar_no}:") and ev.primary_bbox is not None
            ]
            if bar_boxes:
                x0 = max(0, int(min(b.x for b in bar_boxes)) - 24)
                y0 = max(0, int(min(b.y for b in bar_boxes)) - 32)
                x1 = min(w, int(max(b.x + b.width for b in bar_boxes)) + 24)
                y1 = min(h, int(max(b.y + b.height for b in bar_boxes)) + 36)
            else:
                # Fallback horizontal slice around bar proportion
                frac0 = max(0.0, (bar_no - 1) / total_bars)
                frac1 = min(1.0, bar_no / total_bars)
                y0, y1 = 0, h
                x0 = max(0, int(frac0 * w) - 20)
                x1 = min(w, int(frac1 * w) + 20)
            if x1 > x0 + 8 and y1 > y0 + 8:
                out_path = tmp_dir / f"bar_{bar_no}.png"
                cv2.imwrite(str(out_path), img[y0:y1, x0:x1])
                crops[bar_no] = out_path
        return crops

    def _run_secondary(self, crop_path: Path) -> SongScore | None:
        if self._secondary_recognizer is not None:
            return self._secondary_recognizer(crop_path)
        try:
            from backend.omr.gemini_jianpu import recognize_jianpu_with_gemini

            res = recognize_jianpu_with_gemini(crop_path)
            return res.song_score
        except Exception:
            return None
