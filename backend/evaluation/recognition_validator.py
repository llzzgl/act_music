"""Recognition-quality checks for the unified evaluation report.

OMR output must be judged on the music data it produced, never on the external
engine's exit code alone.  Two kinds of evidence are available:

* intrinsic evidence (always): recognition status, parse warnings, note count,
  staff/part coverage, structural validity of the parsed score;
* reference evidence (optional): note recall/precision, onset and duration
  accuracy, key and time-signature agreement against a hand-checked score.

Thresholds below are an initial engineering policy, deliberately conservative
and easy to tune.  They produce risk hints and a routing grade (A/B/C/D), not a
single "music quality score".
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from backend.evaluation.evaluation_report import CheckResult, CheckStatus

# Reference-based thresholds (initial policy; calibrate on real samples).
RECALL_PASS = 0.98
RECALL_FAIL = 0.80
PRECISION_PASS = 0.98
ONSET_PASS = 0.98
DURATION_PASS = 0.98

GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"
GRADE_D = "D"


@dataclass(frozen=True)
class RecognitionAssessment:
    """Outcome of the recognition checks, including the routing grade."""

    grade: str
    manual_review_required: bool
    checks: tuple[CheckResult, ...] = ()
    quality_report: dict[str, Any] = field(default_factory=dict)
    messages: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "grade": self.grade,
            "manual_review_required": self.manual_review_required,
            "quality_report": self.quality_report,
            "checks": [check.as_dict() for check in self.checks],
            "messages": list(self.messages),
        }


def assess_recognition(result: Any) -> RecognitionAssessment:
    """Assess one :class:`ScoreRecognitionResult` without reference dependency.

    The result may already carry ``quality_report`` (computed against a
    hand-checked reference); otherwise only intrinsic evidence is used.
    """
    checks: list[CheckResult] = []
    score = result.song_score
    quality = dict(result.quality_report or {})

    status_value = getattr(result.status, "value", str(result.status))
    if score is None or status_value == "failed":
        checks.append(
            CheckResult(
                name="recognition_status",
                status=CheckStatus.FAIL,
                message="recognition produced no usable score; re-upload or try another image",
                metrics={"status": status_value},
            )
        )
        return RecognitionAssessment(
            grade=GRADE_D,
            manual_review_required=True,
            checks=tuple(checks),
            quality_report=_quality_report(
                quality, None, getattr(result, "expected_staves", None)
            ),
            messages=("recognition failed",),
        )

    if status_value == "partial":
        checks.append(
            CheckResult(
                name="recognition_status",
                status=CheckStatus.WARN,
                message="recognition completed with warnings; inspect the score before generating",
                metrics={"status": status_value, "warnings": len(result.warnings)},
            )
        )
    else:
        checks.append(
            CheckResult(
                name="recognition_status",
                status=CheckStatus.PASS,
                message="recognition completed without warnings",
                metrics={"status": status_value},
            )
        )

    notes = list(score.all_notes)
    if not notes:
        checks.append(
            CheckResult(
                name="note_evidence",
                status=CheckStatus.FAIL,
                message="the recognised score contains no notes",
                metrics={"notes": 0},
            )
        )
        return RecognitionAssessment(
            grade=GRADE_C,
            manual_review_required=True,
            checks=tuple(checks),
            quality_report=_quality_report(
            quality, score, getattr(result, "expected_staves", None)
        ),
            messages=("no notes recognised",),
        )

    checks.append(
        CheckResult(
            name="note_evidence",
            status=CheckStatus.PASS,
            message=f"{len(notes)} note(s) recognised",
            metrics={"notes": len(notes)},
        )
    )

    structural_ok = _structural_validity(score)
    checks.append(
        CheckResult(
            name="structural_validity",
            status=CheckStatus.PASS if structural_ok else CheckStatus.FAIL,
            message="measures, sections and note bindings are consistent"
            if structural_ok
            else "the parsed score fails structural validation",
        )
    )

    coverage, missing_staves, undeclared = _staff_coverage(score)
    checks.append(
        CheckResult(
            name="part_coverage",
            status=CheckStatus.WARN if missing_staves or undeclared else CheckStatus.PASS,
            message=(
                f"no notes were recognised on staff {missing_staves}"
                if missing_staves
                else "every declared staff has notes"
            ),
            metrics={"coverage": round(coverage, 4), "missing_staves": missing_staves},
        )
    )
    if missing_staves:
        checks[-1] = CheckResult(
            name="part_coverage",
            status=CheckStatus.WARN,
            message="no notes were recognised for staff/staves " + ", ".join(str(s) for s in missing_staves),
            metrics={"coverage": round(coverage, 4), "missing_staves": missing_staves},
        )

    expected_staves = getattr(result, "expected_staves", None)
    if expected_staves and expected_staves > 1:
        recognised = len({int(note.staff_id) for note in notes})
        if recognised < expected_staves:
            checks.append(
                CheckResult(
                    name="staff_expectation",
                    status=CheckStatus.WARN,
                    message=(
                        f"the image appears to contain {expected_staves} staves but the "
                        f"recognised score has {recognised}; check whether a staff "
                        "(for example the bass line) was missed"
                    ),
                    metrics={
                        "expected_staves": expected_staves,
                        "recognized_staves": recognised,
                    },
                )
            )

    if quality.get("reference_notes"):
        checks.extend(_reference_checks(quality))
        if not quality.get("key_match", True):
            checks.append(
                CheckResult(
                    name="key_signature",
                    status=CheckStatus.WARN,
                    message=f"key mismatch: reference {quality.get('key_reference')} vs "
                    f"recognised {quality.get('key_recognized')}",
                )
            )
        if not quality.get("time_signature_match", True):
            checks.append(
                CheckResult(
                    name="time_signature",
                    status=CheckStatus.WARN,
                    message=f"time-signature mismatch: reference {quality.get('time_signature_reference')} "
                    f"vs recognised {quality.get('time_signature_recognized')}",
                )
            )

    failed = any(check.status is CheckStatus.FAIL for check in checks)
    warned = any(check.status is CheckStatus.WARN for check in checks)
    grade = GRADE_C if failed else GRADE_B if warned else GRADE_A
    messages = tuple(
        f"[{check.status.value}] {check.name}: {check.message}"
        for check in checks
        if check.status in (CheckStatus.WARN, CheckStatus.FAIL)
    )
    return RecognitionAssessment(
        grade=grade,
        manual_review_required=grade != GRADE_A,
        checks=tuple(checks),
        quality_report=_quality_report(
            quality, score, getattr(result, "expected_staves", None)
        ),
        messages=messages,
    )


def _reference_checks(quality: dict[str, Any]) -> list[CheckResult]:
    checks: list[CheckResult] = []
    recall = float(quality.get("note_recall", 0.0))
    checks.append(
        CheckResult(
            name="note_recall",
            status=CheckStatus.FAIL
            if recall < RECALL_FAIL
            else CheckStatus.WARN
            if recall < RECALL_PASS
            else CheckStatus.PASS,
            message=f"note recall {recall:.3f} ({quality.get('matched', 0)}/"
            f"{quality.get('reference_notes', 0)} reference notes matched)",
            metrics={"note_recall": recall},
        )
    )
    reference_notes = int(quality.get("reference_notes", 0))
    recognized_notes = int(quality.get("recognized_notes", 0))
    matched = int(quality.get("matched", 0))
    precision = matched / recognized_notes if recognized_notes else 0.0
    checks.append(
        CheckResult(
            name="note_precision",
            status=CheckStatus.WARN if precision < PRECISION_PASS else CheckStatus.PASS,
            message=f"note precision {precision:.3f} ({matched}/{recognized_notes} recognised notes matched)",
            metrics={"note_precision": round(precision, 4)},
        )
    )
    for name, key, label in (
        ("onset_accuracy", "onset_accuracy", "onset"),
        ("duration_accuracy", "duration_accuracy", "duration"),
    ):
        value = float(quality.get(key, 0.0))
        checks.append(
            CheckResult(
                name=name,
                status=CheckStatus.WARN
                if value < (ONSET_PASS if key == "onset_accuracy" else DURATION_PASS)
                else CheckStatus.PASS,
                message=f"{label} accuracy {value:.3f}",
                metrics={key: value},
            )
        )
    if reference_notes and recognized_notes == 0:
        checks.append(
            CheckResult(
                name="reference_evidence",
                status=CheckStatus.FAIL,
                message="the reference has notes but recognition produced none",
            )
        )
    return checks


def _staff_coverage(score: Any) -> tuple[float, list[int], list[int]]:
    declared: set[tuple[str, int]] = set()
    for part in getattr(score, "parts", ()):
        for staff in part.staff_ids:
            declared.add((part.part_id, int(staff)))
    counts = Counter((note.part_id, int(note.staff_id)) for note in score.all_notes)
    if not declared:
        declared = set(counts)
    missing = sorted({staff for (_, staff) in declared - set(counts)})
    undeclared = sorted({staff for (_, staff) in set(counts) - declared})
    covered = len(declared & set(counts))
    coverage = covered / len(declared) if declared else 1.0
    return coverage, missing, undeclared


def _structural_validity(score: Any) -> bool:
    try:
        score.validate()
    except Exception:  # noqa: BLE001 - validation failure is the evidence we report
        return False
    return True


def _quality_report(
    quality: dict[str, Any], score: Any, expected_staves: int | None = None
) -> dict[str, Any]:
    from backend.omr.quality import _compute_bar_rhythm_integrity, _compute_human_review_rate

    report: dict[str, Any] = {
        "note_recall": round(float(quality.get("note_recall", 0.0)), 4),
        "note_precision": round(
            float(quality.get("matched", 0)) / float(quality.get("recognized_notes", 1) or 1), 4
        )
        if quality.get("recognized_notes")
        else 0.0,
        "pitch_accuracy": round(float(quality.get("pitch_accuracy", 0.0)), 4),
        "octave_accuracy": round(float(quality.get("octave_accuracy", 0.0)), 4),
        "onset_accuracy": round(float(quality.get("onset_accuracy", 0.0)), 4),
        "duration_accuracy": round(float(quality.get("duration_accuracy", 0.0)), 4),
        "strict_musical_duration_accuracy": round(
            float(quality.get("strict_musical_duration_accuracy", 0.0)), 4
        ),
        "mean_onset_beat_error": round(float(quality.get("mean_onset_beat_error", 0.0)), 4),
        "missing_note_rate": round(float(quality.get("missing_note_rate", 0.0)), 4),
        "extra_note_rate": round(float(quality.get("extra_note_rate", 0.0)), 4),
        "bar_rhythm_integrity_rate": round(
            float(
                quality.get(
                    "bar_rhythm_integrity_rate",
                    _compute_bar_rhythm_integrity(score) if score is not None else 0.0,
                )
            ),
            4,
        ),
        "auto_fix_precision": quality.get("auto_fix_precision"),
        "human_review_rate": round(
            float(
                quality.get(
                    "human_review_rate",
                    _compute_human_review_rate(score) if score is not None else 0.0,
                )
            ),
            4,
        ),
        "octave_error_count": int(quality.get("octave_error_count", 0)),
        "semitone_error_count": int(quality.get("semitone_error_count", 0)),
        "duration_error_count": int(quality.get("duration_error_count", 0)),
        "part_coverage": 0.0,
        "structural_validity": False,
        "reference_available": bool(quality.get("reference_notes")),
        # Kept so a stored report can be re-assessed without losing evidence.
        "reference_notes": int(quality.get("reference_notes", 0)),
        "recognized_notes": int(quality.get("recognized_notes", 0)),
        "matched": int(quality.get("matched", 0)),
        "missing": quality.get("missing", []),
        "extra": quality.get("extra", []),
        "key_reference": quality.get("key_reference", ""),
        "key_recognized": quality.get("key_recognized", ""),
        "key_match": quality.get("key_match"),
        "time_signature_reference": quality.get("time_signature_reference", ""),
        "time_signature_recognized": quality.get("time_signature_recognized", ""),
        "time_signature_match": quality.get("time_signature_match"),
    }
    if score is not None:
        coverage, missing, _ = _staff_coverage(score)
        report["part_coverage"] = round(coverage, 4)
        report["structural_validity"] = _structural_validity(score)
        report["missing_staves"] = missing
    if expected_staves:
        report["expected_staves"] = expected_staves
    return report
