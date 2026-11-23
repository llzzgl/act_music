"""Auto recognition mode: staff first, jianpu when no staff score is found."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from backend.omr.recognition import RecognitionStatus, ScoreRecognitionResult
from backend.services.recognition_service import _recognize


def _result(
    engine: str,
    score: object | None,
    *,
    status: RecognitionStatus = RecognitionStatus.OK,
    errors: tuple[str, ...] = (),
    warnings: tuple[str, ...] = (),
) -> ScoreRecognitionResult:
    return ScoreRecognitionResult(
        status=status,
        source_path=Path("score.jpg"),
        source_type="image",
        engine=engine,
        engine_version="test",
        song_score=score,  # type: ignore[arg-type]
        mxl_path=None,
        prepared_images=(),
        warnings=warnings,
        errors=errors,
    )


def test_auto_recognition_falls_back_to_jianpu() -> None:
    staff = _result(
        "audiveris",
        None,
        status=RecognitionStatus.FAILED,
        errors=("OMR failed",),
    )
    jianpu = _result("rule_based_jianpu", object(), warnings=("header defaulted",))
    with (
        patch(
            "backend.services.recognition_service.recognize_score",
            return_value=staff,
        ) as staff_engine,
        patch(
            "backend.services.recognition_service.recognize_jianpu",
            return_value=jianpu,
        ) as jianpu_engine,
    ):
        result = _recognize("score.jpg", work_dir="work", kind="auto")

    staff_engine.assert_called_once()
    jianpu_engine.assert_called_once()
    assert result.engine == "rule_based_jianpu"
    assert result.song_score is not None
    assert "自动改用简谱" in result.warnings[0]


def test_auto_recognition_keeps_staff_result_without_fallback() -> None:
    staff = _result("audiveris", object())
    with (
        patch(
            "backend.services.recognition_service.recognize_score",
            return_value=staff,
        ),
        patch(
            "backend.services.recognition_service.recognize_jianpu",
        ) as jianpu_engine,
    ):
        result = _recognize("score.jpg", work_dir="work", kind="auto")

    assert result is staff
    jianpu_engine.assert_not_called()
