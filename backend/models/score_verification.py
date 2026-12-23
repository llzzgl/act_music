"""Data models for the independent Score Verification & Correction Engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class IssueCategory(str, Enum):
    DURATION = "duration"
    PITCH = "pitch"
    OCTAVE = "octave"
    STRUCTURE = "structure"


class IssueSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EvidenceSource(str, Enum):
    VISUAL_CV = "visual_cv"
    OCR_BOX = "ocr_box"
    DOLCE_SVG = "dolce_svg"
    MUSIC_THEORY = "music_theory"
    METRIC_GRID = "metric_grid"
    PHRASE_SIMILARITY = "phrase_similarity"
    MULTI_ENGINE = "multi_engine"


@dataclass(frozen=True)
class VisualBBox:
    """Image-space bounding box (pixel coordinates by default)."""

    x: float
    y: float
    width: float
    height: float
    normalized: bool = False
    page: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(float(self.x), 3),
            "y": round(float(self.y), 3),
            "width": round(float(self.width), 3),
            "height": round(float(self.height), 3),
            "normalized": bool(self.normalized),
            "page": int(self.page),
        }


@dataclass(frozen=True)
class VisualSymbolEvidence:
    """Localized visual symbol evidence for a single note/event."""

    bar_number: int
    note_index: int
    score_type: str = "jianpu"  # "jianpu" | "staff"
    digit_box: VisualBBox | None = None
    octave_above_boxes: tuple[VisualBBox, ...] = ()
    octave_below_boxes: tuple[VisualBBox, ...] = ()
    underline_boxes: tuple[VisualBBox, ...] = ()
    dot_box: VisualBBox | None = None
    dash_boxes: tuple[VisualBBox, ...] = ()
    notehead_box: VisualBBox | None = None
    stem_box: VisualBBox | None = None
    beam_boxes: tuple[VisualBBox, ...] = ()
    staff_y_positions: tuple[float, ...] = ()
    ledger_line_count: int = 0
    underline_count: int = 0
    octave_dots_above: int = 0
    octave_dots_below: int = 0
    octave_dot_status: str = "unknown"  # "detected" | "confirmed_none" | "unknown"
    has_dot: bool = False
    dash_count: int = 0
    tuplet_bracket: bool = False
    estimated_duration: float | None = None
    confidence: float = 0.0
    source_method: str = "none"

    @property
    def primary_bbox(self) -> VisualBBox | None:
        return self.digit_box or self.notehead_box

    def to_dict(self) -> dict[str, Any]:
        return {
            "bar_number": self.bar_number,
            "note_index": self.note_index,
            "score_type": self.score_type,
            "digit_box": self.digit_box.to_dict() if self.digit_box else None,
            "octave_above_boxes": [b.to_dict() for b in self.octave_above_boxes],
            "octave_below_boxes": [b.to_dict() for b in self.octave_below_boxes],
            "underline_boxes": [b.to_dict() for b in self.underline_boxes],
            "dot_box": self.dot_box.to_dict() if self.dot_box else None,
            "dash_boxes": [b.to_dict() for b in self.dash_boxes],
            "notehead_box": self.notehead_box.to_dict() if self.notehead_box else None,
            "stem_box": self.stem_box.to_dict() if self.stem_box else None,
            "beam_boxes": [b.to_dict() for b in self.beam_boxes],
            "staff_y_positions": list(self.staff_y_positions),
            "ledger_line_count": self.ledger_line_count,
            "underline_count": self.underline_count,
            "octave_dots_above": self.octave_dots_above,
            "octave_dots_below": self.octave_dots_below,
            "octave_dot_status": self.octave_dot_status,
            "has_dot": self.has_dot,
            "dash_count": self.dash_count,
            "tuplet_bracket": self.tuplet_bracket,
            "estimated_duration": self.estimated_duration,
            "confidence": round(float(self.confidence), 3),
            "source_method": self.source_method,
        }


@dataclass(frozen=True)
class VerificationCandidate:
    """A ranked candidate correction for a suspicious note/bar."""

    value: Any
    label: str
    score: float
    confidence: float
    reason: str
    evidence_sources: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "label": self.label,
            "score": round(float(self.score), 4),
            "confidence": round(float(self.confidence), 3),
            "reason": self.reason,
            "evidence_sources": list(self.evidence_sources),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class VerificationIssue:
    """A single suspicious note, duration, octave, or structural item."""

    issue_id: str
    bar_number: int
    note_index: int | None
    note_start_beat: float | None
    category: IssueCategory
    severity: IssueSeverity
    original_value: Any
    suggested_value: Any
    candidates: tuple[VerificationCandidate, ...]
    reason: str
    evidence_sources: tuple[str, ...]
    confidence: float
    auto_applicable: bool = False
    status: str = "pending"  # "pending" | "accepted" | "rejected" | "auto_applied"
    bbox: VisualBBox | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id,
            "bar_number": self.bar_number,
            "note_index": self.note_index,
            "note_start_beat": (
                round(float(self.note_start_beat), 4)
                if self.note_start_beat is not None
                else None
            ),
            "category": self.category.value,
            "severity": self.severity.value,
            "original_value": self.original_value,
            "suggested_value": self.suggested_value,
            "candidates": [c.to_dict() for c in self.candidates],
            "reason": self.reason,
            "evidence_sources": list(self.evidence_sources),
            "confidence": round(float(self.confidence), 3),
            "auto_applicable": bool(self.auto_applicable),
            "status": self.status,
            "bbox": self.bbox.to_dict() if self.bbox else None,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerificationIssue:
        bbox_raw = data.get("bbox")
        bbox = (
            VisualBBox(
                x=float(bbox_raw["x"]),
                y=float(bbox_raw["y"]),
                width=float(bbox_raw["width"]),
                height=float(bbox_raw["height"]),
                normalized=bool(bbox_raw.get("normalized", False)),
                page=int(bbox_raw.get("page", 1)),
            )
            if isinstance(bbox_raw, dict)
            else None
        )
        cands = tuple(
            VerificationCandidate(
                value=c.get("value"),
                label=str(c.get("label", "")),
                score=float(c.get("score", 0.0)),
                confidence=float(c.get("confidence", 0.0)),
                reason=str(c.get("reason", "")),
                evidence_sources=tuple(c.get("evidence_sources") or ()),
                metadata=dict(c.get("metadata") or {}),
            )
            for c in (data.get("candidates") or ())
            if isinstance(c, dict)
        )
        return cls(
            issue_id=str(data["issue_id"]),
            bar_number=int(data["bar_number"]),
            note_index=data.get("note_index"),
            note_start_beat=data.get("note_start_beat"),
            category=IssueCategory(str(data["category"])),
            severity=IssueSeverity(str(data.get("severity", "warning"))),
            original_value=data.get("original_value"),
            suggested_value=data.get("suggested_value"),
            candidates=cands,
            reason=str(data.get("reason", "")),
            evidence_sources=tuple(data.get("evidence_sources") or ()),
            confidence=float(data.get("confidence", 0.0)),
            auto_applicable=bool(data.get("auto_applicable", False)),
            status=str(data.get("status", "pending")),
            bbox=bbox,
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class VerificationSummary:
    """Aggregate counts displayed in the Smart Verification Panel."""

    total_notes: int
    normal_notes: int
    duration_issues: int
    pitch_issues: int
    octave_issues: int
    structure_issues: int
    auto_fixable_count: int
    high_confidence_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ScoreVerificationReport:
    """Full output of ScoreVerifier without mutating the original OMR score."""

    score_id: str
    source_type: str
    engine: str
    summary: VerificationSummary
    issues: tuple[VerificationIssue, ...]
    visual_evidence: dict[str, VisualSymbolEvidence] = field(default_factory=dict)
    before_after_diff: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "score_id": self.score_id,
            "source_type": self.source_type,
            "engine": self.engine,
            "summary": self.summary.to_dict(),
            "issues": [issue.to_dict() for issue in self.issues],
            "visual_evidence": {k: v.to_dict() for k, v in self.visual_evidence.items()},
            "before_after_diff": list(self.before_after_diff),
            "metadata": dict(self.metadata),
        }
