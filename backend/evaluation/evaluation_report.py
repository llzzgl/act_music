"""Rule-based music quality evaluation reports.

The project distinguishes three evaluation layers (see AGENTS.md ch. 17):

1. automated checks (this package),
2. ordinary-listener review of the generated audio,
3. occasional expert spot checks.

This module defines the shared report vocabulary.  A check is never a verdict
about whether music is *good*: :class:`CheckStatus.FAIL` means the data is
provably wrong (an unmatched note-off, a silent WAV, ...), while
:class:`CheckStatus.WARN` is a risk hint that a human may want to inspect.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CheckStatus(str, Enum):
    """Outcome of one automated check."""

    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True)
class CheckResult:
    """One named check with a human-readable message and optional metrics."""

    name: str
    status: CheckStatus
    message: str
    metrics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "message": self.message,
            "metrics": self.metrics,
        }


@dataclass(frozen=True)
class CheckSection:
    """A group of checks (structure, midi, harmony, arrangement, audio)."""

    name: str
    checks: tuple[CheckResult, ...] = ()

    @property
    def counts(self) -> dict[str, int]:
        counts = {status.value: 0 for status in CheckStatus}
        for check in self.checks:
            counts[check.status.value] += 1
        return counts

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.FAIL)

    @property
    def warned(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.WARN)

    @property
    def status(self) -> CheckStatus:
        if self.failed:
            return CheckStatus.FAIL
        if self.warned:
            return CheckStatus.WARN
        if any(check.status is CheckStatus.PASS for check in self.checks):
            return CheckStatus.PASS
        return CheckStatus.SKIP

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "counts": self.counts,
            "checks": [check.as_dict() for check in self.checks],
        }


@dataclass(frozen=True)
class MusicEvaluationReport:
    """The complete automated quality report for one generated arrangement.

    ``manual_review_required`` is a routing hint, not a quality score.  It is
    true when any check failed or warned, so an operator knows where to look
    beyond the passing counters.
    """

    song_id: str
    title: str
    pattern: str
    structure: CheckSection
    midi: CheckSection
    harmony: CheckSection
    arrangement: CheckSection
    audio: CheckSection
    recognition: CheckSection | None = None
    recognition_grade: str | None = None

    @property
    def sections(self) -> tuple[CheckSection, ...]:
        sections = (self.structure, self.midi, self.harmony, self.arrangement, self.audio)
        if self.recognition is not None:
            return (*sections, self.recognition)
        return sections

    @property
    def totals(self) -> dict[str, int]:
        totals = {status.value: 0 for status in CheckStatus}
        for section in self.sections:
            for status, count in section.counts.items():
                totals[status] += count
        return totals

    @property
    def warnings(self) -> tuple[str, ...]:
        lines: list[str] = []
        for section in self.sections:
            for check in section.checks:
                if check.status in (CheckStatus.WARN, CheckStatus.FAIL):
                    lines.append(f"[{section.name}] {check.name}: {check.message}")
        return tuple(lines)

    @property
    def manual_review_required(self) -> bool:
        return any(check.status in (CheckStatus.WARN, CheckStatus.FAIL)
                   for section in self.sections for check in section.checks)

    # The names used by the specification / JSON consumers.
    @property
    def structure_checks(self) -> tuple[CheckResult, ...]:
        return self.structure.checks

    @property
    def midi_checks(self) -> tuple[CheckResult, ...]:
        return self.midi.checks

    @property
    def harmony_checks(self) -> tuple[CheckResult, ...]:
        return self.harmony.checks

    @property
    def arrangement_checks(self) -> tuple[CheckResult, ...]:
        return self.arrangement.checks

    @property
    def audio_checks(self) -> tuple[CheckResult, ...]:
        return self.audio.checks

    def as_dict(self) -> dict[str, Any]:
        totals = self.totals
        payload: dict[str, Any] = {
            "song_id": self.song_id,
            "title": self.title,
            "pattern": self.pattern,
            "summary": {
                "fail": totals["fail"],
                "warn": totals["warn"],
                "pass": totals["pass"],
                "skip": totals["skip"],
                "manual_review_required": self.manual_review_required,
            },
            "structure_checks": self.structure.as_dict(),
            "midi_checks": self.midi.as_dict(),
            "harmony_checks": self.harmony.as_dict(),
            "arrangement_checks": self.arrangement.as_dict(),
            "audio_checks": self.audio.as_dict(),
            "warnings": list(self.warnings),
            "manual_review_required": self.manual_review_required,
        }
        if self.recognition is not None:
            payload["recognition_checks"] = self.recognition.as_dict()
            payload["recognition_grade"] = self.recognition_grade
        return payload


Validator = Callable[..., list[CheckResult]]


def _run(name: str, validator: Validator, *args: Any, **kwargs: Any) -> CheckSection:
    try:
        checks = tuple(validator(*args, **kwargs))
    except Exception as exc:  # noqa: BLE001 - a validator crash must not hide the report
        checks = (
            CheckResult(
                name="validator_error",
                status=CheckStatus.FAIL,
                message=f"{type(exc).__name__}: {exc}",
            ),
        )
    return CheckSection(name=name, checks=checks)


def evaluate_song(
    score: Any,
    *,
    midi_path: str | None = None,
    wav_path: str | None = None,
    recognition: Any | None = None,
) -> MusicEvaluationReport:
    """Run every automated validator and assemble one report.

    MIDI and audio sections become ``skip`` when the corresponding file was not
    produced (e.g. ``--no-render``), so a data-only run still yields a report.
    When ``recognition`` (a :class:`ScoreRecognitionResult`) is given, its
    quality evidence becomes an extra ``recognition`` section and decides the
    A/B/C/D routing grade.
    """
    # Imported lazily so every validator can import the report vocabulary
    # without a circular import at module load time.
    from backend.evaluation import (
        arrangement_validator,
        audio_validator,
        harmony_validator,
        midi_validator,
        recognition_validator,
        score_validator,
    )

    structure = _run("structure", score_validator.validate_score, score)
    midi = _run("midi", midi_validator.validate_midi, midi_path, score) if midi_path else CheckSection(
        "midi",
        (
            CheckResult(
                name="midi_skipped",
                status=CheckStatus.SKIP,
                message="MIDI validation skipped: no file was written",
            ),
        ),
    )
    harmony = _run("harmony", harmony_validator.validate_harmony, score)
    arrangement = _run("arrangement", arrangement_validator.validate_arrangement, score)
    audio = (
        _run(
            "audio",
            audio_validator.validate_audio,
            wav_path,
            expected_seconds=score.duration_seconds,
        )
        if wav_path
        else CheckSection(
            "audio",
            (
                CheckResult(
                    name="audio_skipped",
                    status=CheckStatus.SKIP,
                    message="audio validation skipped: no WAV was rendered",
                ),
            ),
        )
    )
    recognition_section: CheckSection | None = None
    recognition_grade: str | None = None
    if recognition is not None:
        assessment = recognition_validator.assess_recognition(recognition)
        recognition_section = CheckSection("recognition", assessment.checks)
        recognition_grade = assessment.grade

    return MusicEvaluationReport(
        song_id=score.song_id,
        title=score.title,
        pattern=score.arrangement.pattern,
        structure=structure,
        midi=midi,
        harmony=harmony,
        arrangement=arrangement,
        audio=audio,
        recognition=recognition_section,
        recognition_grade=recognition_grade,
    )


def format_report(report: MusicEvaluationReport) -> str:
    """Compact human-readable summary for the CLI."""
    totals = report.totals
    lines = [
        f"evaluation: {totals['fail']} failed, {totals['warn']} warning(s), "
        f"{totals['pass']} passed, {totals['skip']} skipped"
    ]
    for section in report.sections:
        status = section.status.value.upper()
        lines.append(f"  {section.name:<11} {status:<4} ({section.counts['pass']} pass)")
        for check in section.checks:
            if check.status in (CheckStatus.WARN, CheckStatus.FAIL):
                lines.append(f"    - {check.status.value}: {check.name}: {check.message}")
    if report.manual_review_required:
        lines.append("  manual review: recommended (see warnings above)")
    else:
        lines.append("  manual review: not required by automated checks")
    return "\n".join(lines)
