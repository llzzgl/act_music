"""Unit tests for Stage C recognition grading loop."""

from __future__ import annotations

from types import SimpleNamespace

from backend.models.score_verification import (
    IssueCategory,
    IssueSeverity,
    ScoreVerificationReport,
    VerificationIssue,
    VerificationSummary,
)
from backend.services.recognition_service import _finalize_recognition_assessment


def _make_report(
    *,
    total_notes: int = 20,
    severities: list[IssueSeverity] = (),
) -> ScoreVerificationReport:
    issues = tuple(
        VerificationIssue(
            issue_id=f"i-{idx}",
            bar_number=1,
            note_index=idx,
            note_start_beat=float(idx),
            category=IssueCategory.DURATION,
            severity=sev,
            original_value=1.0,
            suggested_value=0.5,
            candidates=(),
            reason="test",
            evidence_sources=("metric_grid",),
            confidence=0.8,
        )
        for idx, sev in enumerate(severities)
    )
    summary = VerificationSummary(
        total_notes=total_notes,
        normal_notes=max(0, total_notes - len(issues)),
        duration_issues=len(issues),
        pitch_issues=0,
        octave_issues=0,
        structure_issues=0,
        auto_fixable_count=0,
        high_confidence_count=0,
    )
    return ScoreVerificationReport(
        score_id="s1",
        source_type="jianpu",
        engine="dolce",
        summary=summary,
        issues=issues,
    )


def test_clean_verifier_preserves_grade_a():
    assessment = SimpleNamespace(
        grade="A",
        manual_review_required=False,
        quality_report={"note_count": 20},
    )
    final_grade, review, quality = _finalize_recognition_assessment(
        assessment,
        _make_report(total_notes=20, severities=[]),
    )
    assert final_grade == "A"
    assert review is False
    assert quality["structure_grade"] == "A"
    assert quality["verification_grade"] == "A"
    assert quality["final_grade"] == "A"


def test_single_error_downgrades_a_to_b_and_requests_review():
    assessment = SimpleNamespace(
        grade="A",
        manual_review_required=False,
        quality_report={},
    )
    final_grade, review, quality = _finalize_recognition_assessment(
        assessment,
        _make_report(total_notes=20, severities=[IssueSeverity.ERROR]),
    )
    assert final_grade == "B"
    assert review is True
    assert quality["structure_grade"] == "A"
    assert quality["verification_grade"] == "B"


def test_many_errors_downgrade_a_to_c():
    assessment = SimpleNamespace(
        grade="A",
        manual_review_required=False,
        quality_report={},
    )
    final_grade, review, quality = _finalize_recognition_assessment(
        assessment,
        _make_report(
            total_notes=20,
            severities=[IssueSeverity.ERROR, IssueSeverity.ERROR, IssueSeverity.ERROR],
        ),
    )
    assert final_grade == "C"
    assert review is True
    assert quality["verification_grade"] == "C"


def test_clean_verifier_never_upgrades_structural_grade_b():
    assessment = SimpleNamespace(
        grade="B",
        manual_review_required=True,
        quality_report={},
    )
    final_grade, review, quality = _finalize_recognition_assessment(
        assessment,
        _make_report(total_notes=20, severities=[]),
    )
    assert final_grade == "B"
    assert review is True
    assert quality["structure_grade"] == "B"
    assert quality["verification_grade"] == "A"
