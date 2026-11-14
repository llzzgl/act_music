"""Automated music quality evaluation (phase-3 engineering layer).

Import the stable surface from here::

    from backend.evaluation import evaluate_song, format_report

The individual validators can also be used directly by tests or tooling.
"""

from backend.evaluation.evaluation_report import (
    CheckResult,
    CheckSection,
    CheckStatus,
    MusicEvaluationReport,
    evaluate_song,
    format_report,
)

__all__ = [
    "CheckResult",
    "CheckSection",
    "CheckStatus",
    "MusicEvaluationReport",
    "evaluate_song",
    "format_report",
]
