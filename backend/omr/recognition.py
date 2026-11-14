"""Unified score-recognition adapter.

The adapter owns the engine-independent result shape and delegates to a concrete
engine.  Parsing MusicXML into :class:`~backend.models.song_score.SongScore`
stays in :mod:`backend.music.musicxml_parser`; this module never duplicates it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from backend.models.song_score import SongScore
from backend.music.musicxml_parser import MusicXMLParseResult, parse_musicxml
from backend.omr.audiveris_engine import AudiverisError, audiveris_version, run_batch
from backend.omr.image_preprocessor import (
    ImagePreparationError,
    estimate_staff_count,
    prepare_image,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = PROJECT_ROOT / "storage" / "worktmp" / "recognition"


class RecognitionStatus(str, Enum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class ScoreRecognitionResult:
    """Engine-independent outcome of recognising one score image."""

    status: RecognitionStatus
    source_path: Path
    source_type: str
    engine: str
    engine_version: str
    song_score: SongScore | None
    mxl_path: Path | None
    prepared_images: tuple[Path, ...]
    output_files: tuple[Path, ...] = ()
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    metadata: dict[str, object] = field(default_factory=dict)
    statistics: dict[str, object] = field(default_factory=dict)
    expected_staves: int | None = None
    quality_report: dict[str, object] | None = None
    manual_review_required: bool = False
    grade: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is RecognitionStatus.OK

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "source_path": str(self.source_path),
            "source_type": self.source_type,
            "engine": self.engine,
            "engine_version": self.engine_version,
            "mxl_path": str(self.mxl_path) if self.mxl_path else None,
            "prepared_images": [str(path) for path in self.prepared_images],
            "output_files": [str(path) for path in self.output_files],
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            "metadata": dict(self.metadata),
            "statistics": dict(self.statistics),
            "expected_staves": self.expected_staves,
            "quality_report": dict(self.quality_report) if self.quality_report else None,
            "manual_review_required": self.manual_review_required,
            "grade": self.grade,
            "score": {
                "song_id": self.song_score.song_id,
                "key": self.song_score.key,
                "measures": len(self.song_score.measures),
                "notes": len(self.song_score.notes),
                "duration_beats": self.song_score.total_beats,
            }
            if self.song_score
            else None,
        }


def recognize_score(
    image: str | Path,
    *,
    work_dir: str | Path | None = None,
    timeout: int = 240,
    parse: bool = True,
) -> ScoreRecognitionResult:
    """Run the full recognition chain for one image/PDF page set.

    Failures are reported in the result instead of being collapsed into a bare
    exception, so callers can distinguish an OMR failure from a parser failure.
    """
    source = Path(image).expanduser().resolve()
    if work_dir is not None:
        work = Path(work_dir)
    else:
        work = _ensure_work_root() / f"run-{uuid.uuid4().hex[:10]}"
    work.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    errors: list[str] = []
    metadata: dict[str, object] = {"work_dir": str(work)}

    try:
        prepared = prepare_image(source, work / "prepared")
    except ImagePreparationError as exc:
        return _failed(source, "prepared", str(exc), work)

    warnings.extend(prepared.warnings)
    metadata["preparation"] = prepared.as_dict()
    staff_estimates = [estimate_staff_count(page) for page in prepared.pages]
    expected_staves = max((item.staves for item in staff_estimates), default=0) or None
    metadata["staff_estimates"] = [item.as_dict() for item in staff_estimates]

    try:
        run = run_batch(
            prepared.pages[0],
            work / "audiveris",
            timeout=timeout,
            work_dir=work / "engine-home",
        )
    except AudiverisError as exc:
        return ScoreRecognitionResult(
            status=RecognitionStatus.FAILED,
            source_path=source,
            source_type=str(prepared.metadata.get("source_type", "image")),
            engine="audiveris",
            engine_version=_safe_version(),
            song_score=None,
            mxl_path=None,
            prepared_images=prepared.pages,
            expected_staves=expected_staves,
            warnings=tuple(warnings),
            errors=(f"OMR failed: {exc}",),
            metadata=metadata,
        )

    metadata["omr"] = run.as_dict()
    output_files = tuple(sorted(run.output_dir.glob("*")))
    mxl_path = run.mxl_path
    if mxl_path is None:
        return ScoreRecognitionResult(
            status=RecognitionStatus.FAILED,
            source_path=source,
            source_type=str(prepared.metadata.get("source_type", "image")),
            engine="audiveris",
            engine_version=run.engine_version,
            song_score=None,
            mxl_path=None,
            prepared_images=prepared.pages,
            output_files=output_files,
            warnings=tuple(warnings),
            errors=("OMR produced no MusicXML file",),
            metadata=metadata,
        )

    score: SongScore | None = None
    parse_result: MusicXMLParseResult | None = None
    if parse:
        parse_result = parse_musicxml(mxl_path)
        metadata["parse"] = {
            "song_id": parse_result.song_score.song_id if parse_result.song_score else None,
            "statistics": {
                "part_count": parse_result.statistics.part_count,
                "measure_count": parse_result.statistics.measure_count,
                "note_count": parse_result.statistics.note_count,
                "duration_beats": parse_result.statistics.duration_beats,
            },
            "warnings": list(parse_result.warnings),
            "errors": list(parse_result.errors),
        }
        warnings.extend(parse_result.warnings)
        errors.extend(parse_result.errors)
        score = parse_result.song_score

    if parse and score is None:
        status = RecognitionStatus.FAILED
    elif parse and errors:
        status = RecognitionStatus.PARTIAL
    elif warnings:
        status = RecognitionStatus.PARTIAL
    else:
        status = RecognitionStatus.OK

    return ScoreRecognitionResult(
        status=status,
        source_path=source,
        source_type=str(prepared.metadata.get("source_type", "image")),
        engine="audiveris",
        engine_version=run.engine_version,
        song_score=score,
        mxl_path=mxl_path,
        prepared_images=prepared.pages,
        output_files=output_files,
        expected_staves=expected_staves,
        warnings=tuple(warnings),
        errors=tuple(errors),
        metadata=metadata,
        statistics=_statistics(score),
    )


def _statistics(score: SongScore | None) -> dict[str, object]:
    if score is None:
        return {}
    staves = sorted({(note.part_id, int(note.staff_id)) for note in score.all_notes})
    return {
        "parts": len(score.parts),
        "staves": [f"{part}:{staff}" for part, staff in staves],
        "measures": len(score.measures),
        "notes": len(score.notes),
        "rests": len(score.rests),
        "duration_beats": score.total_beats,
    }


def _failed(source: Path, stage: str, message: str, work: Path) -> ScoreRecognitionResult:
    return ScoreRecognitionResult(
        status=RecognitionStatus.FAILED,
        source_path=source,
        source_type="unknown",
        engine="audiveris",
        engine_version=_safe_version(),
        song_score=None,
        mxl_path=None,
        prepared_images=(),
        errors=(message,),
        metadata={"stage": stage, "work_dir": str(work)},
    )


def _safe_version() -> str:
    try:
        return audiveris_version()
    except AudiverisError:
        return "unavailable"


def _ensure_work_root() -> Path:
    DEFAULT_WORK_ROOT.mkdir(parents=True, exist_ok=True)
    return DEFAULT_WORK_ROOT
