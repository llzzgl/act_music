"""Score-image recognition (OMR) adapters and quality helpers."""

from backend.omr.audiveris_engine import (
    AudiverisError,
    AudiverisRun,
    audiveris_version,
    ensure_available,
    find_audiveris_root,
    run_batch,
)
from backend.omr.image_preprocessor import ImagePreparationError, PreparedImage, prepare_image
from backend.omr.quality import (
    NoteDiff,
    RecognitionQuality,
    compare_scores,
    compare_with_reference,
)
from backend.omr.recognition import (
    RecognitionStatus,
    ScoreRecognitionResult,
    recognize_score,
)

__all__ = [
    "AudiverisError",
    "AudiverisRun",
    "ImagePreparationError",
    "NoteDiff",
    "PreparedImage",
    "RecognitionQuality",
    "RecognitionStatus",
    "ScoreRecognitionResult",
    "audiveris_version",
    "compare_scores",
    "compare_with_reference",
    "ensure_available",
    "find_audiveris_root",
    "prepare_image",
    "recognize_score",
    "run_batch",
]
