"""Recognition orchestration: job row -> worker thread -> run row + revision."""

from __future__ import annotations

import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from backend.config.env import get_gemini_omr_model, is_gemini_omr_enabled
from backend.evaluation.recognition_validator import assess_recognition
from backend.music.pipeline import _extend_incomplete_final_bar
from backend.omr.audiveris_engine import AudiverisError, audiveris_version
from backend.omr.dolce_jianpu import is_dolce_omr_available, recognize_jianpu_with_dolce
from backend.omr.gemini_jianpu import recognize_jianpu_with_gemini
from backend.omr.jianpu_recognition import recognize_jianpu
from backend.omr.recognition import RecognitionStatus, recognize_score
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = PROJECT_ROOT / "storage" / "worktmp" / "api"

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recognition")


class RecognitionStartError(ValueError):
    """Raised when a recognition cannot be queued."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _engine_version() -> str:
    try:
        return audiveris_version()
    except AudiverisError:
        return "unavailable"


def start_recognition(
    store: Store,
    song_id: str,
    *,
    asset_id: str | None = None,
    kind: str = "staff",
    enable_secondary_verification: bool = False,
    db_path: str,
    work_dir: str | Path | None = None,
) -> dict:
    """Queue a recognition run and return the run row immediately."""
    song = store.get_song(song_id)
    if song is None:
        raise RecognitionStartError(f"song not found: {song_id}")
    asset = store.get_asset(asset_id) if asset_id else _latest_original(store, song_id)
    if asset is None:
        raise RecognitionStartError("no uploaded image/PDF is available for this song")
    if asset["song_id"] != song_id:
        raise RecognitionStartError("asset does not belong to this song")
    if kind not in {"staff", "jianpu", "auto"}:
        raise RecognitionStartError(f"unsupported recognition kind: {kind}")

    if kind == "jianpu":
        if is_dolce_omr_available():
            engine = "dolce_jianpu"
            version = "0.9.0"
        elif is_gemini_omr_enabled():
            engine = "gemini_jianpu"
            version = get_gemini_omr_model()
        else:
            engine = "rule_based_jianpu"
            version = "0.1.0"
    elif kind == "staff":
        engine = "audiveris"
        version = _engine_version()
    else:
        engine = "auto"
        version = "auto"
    job = store.create_job(
        song_id, "recognize", {"asset_id": asset["id"], "kind": kind}
    )
    run = store.create_recognition_run(
        song_id,
        asset["id"],
        engine=engine,
        engine_version=version,
        job_id=job["id"],
    )
    store.set_song_status(song_id, "queued")
    work = Path(work_dir) if work_dir else DEFAULT_WORK_ROOT / run["id"]
    _EXECUTOR.submit(
        _run_recognition,
        db_path,
        run["id"],
        job["id"],
        song_id,
        asset["path"],
        str(work),
        kind,
        enable_secondary_verification,
    )
    return run


def _latest_original(store: Store, song_id: str) -> dict | None:
    rows = store.conn.execute(
        "SELECT * FROM assets WHERE song_id = ? AND kind = 'original'"
        " ORDER BY created_at DESC LIMIT 1",
        (song_id,),
    ).fetchall()
    if not rows:
        return None
    return {key: rows[0][key] for key in rows[0].keys()}


def _run_recognition(
    db_path: str,
    run_id: str,
    job_id: str,
    song_id: str,
    image_path: str,
    work_dir: str,
    kind: str = "staff",
    enable_secondary_verification: bool = False,
) -> None:
    """Worker body; runs in the single recognition thread."""
    store = Store(connect(db_path))
    try:
        store.update_job(job_id, "running")
        store.update_recognition_run(run_id, status="processing", started_at=_now())
        store.set_song_status(song_id, "processing")

        result = _recognize(image_path, work_dir=work_dir, kind=kind)
        assessment = assess_recognition(result)

        mxl_asset_id = None
        if result.mxl_path is not None and Path(result.mxl_path).exists():
            mxl_asset = store.add_asset(
                song_id,
                "mxl",
                result.mxl_path,
                content_type="application/vnd.recordare.musicxml",
                size_bytes=Path(result.mxl_path).stat().st_size,
            )
            mxl_asset_id = mxl_asset["id"]

        stored_score = None
        repaired = False
        verification_report = None
        if result.song_score is not None:
            stored_score, repaired = _extend_incomplete_final_bar(result.song_score)

        if stored_score is not None:
            from backend.omr.multi_engine_verifier import MultiEngineVerifier
            from backend.omr.score_verifier import ScoreVerifier

            verification_report = ScoreVerifier().verify(stored_score, image_path=image_path)
            if enable_secondary_verification:
                verification_report = MultiEngineVerifier().verify_suspicious_bars(
                    stored_score,
                    verification_report,
                    image_path=image_path,
                    enabled=True,
                )
            stored_score = replace(
                stored_score,
                metadata={
                    **stored_score.metadata,
                    "verification_report": verification_report.to_dict(),
                },
            )
            store.add_revision(
                song_id,
                stored_score,
                source="omr",
                recognition_run_id=run_id,
                validation={"ok": True, "warnings": list(result.warnings)},
            )
            auto_segments = stored_score.metadata.get("segments")
            if isinstance(auto_segments, list) and auto_segments:
                try:
                    from backend.services.segment_service import replace_segments

                    replace_segments(store, song_id, auto_segments)
                except Exception:  # noqa: BLE001 - auto segments are best-effort
                    pass

        issues = _score_issues(result.song_score) if result.song_score is not None else []
        if repaired:
            issues.append(
                {
                    "measure": len(stored_score.measures) if stored_score is not None else None,
                    "kind": "final_bar_repaired",
                    "message": "最后一个小节没有写满，已按拍号补齐；请确认末尾是否有遗漏的音符或休止",
                }
            )
        if (
            result.expected_staves
            and result.song_score is not None
            and _recognised_staves(result.song_score) < result.expected_staves
        ):
            issues.insert(
                0,
                {
                    "measure": None,
                    "kind": "missing_staff",
                    "message": (
                        f"图片疑似有 {result.expected_staves} 个谱表，识别结果只有 "
                        f"{_recognised_staves(result.song_score)} 个，请检查低声部是否丢失"
                    ),
                },
            )

        final_grade, final_review, merged_quality = _finalize_recognition_assessment(
            assessment,
            verification_report,
        )

        if result.song_score is None or result.status is RecognitionStatus.FAILED:
            run_status = "failed"
        elif final_grade == "A":
            run_status = "completed"
        else:
            run_status = "needs_review"

        store.update_recognition_run(
            run_id,
            status=run_status,
            engine=result.engine,
            engine_version=result.engine_version,
            grade=final_grade,
            manual_review_required=final_review,
            statistics_json=_dump(result.statistics),
            quality_json=_dump(merged_quality),
            warnings_json=_dump(list(result.warnings)),
            errors_json=_dump(list(result.errors)),
            issues_json=_dump(issues),
            mxl_asset_id=mxl_asset_id,
            finished_at=_now(),
        )
        store.set_song_status(song_id, run_status)
        store.update_job(job_id, "done")
    except Exception as exc:  # noqa: BLE001 - task boundary records any failure
        message = f"{type(exc).__name__}: {exc}"
        store.update_recognition_run(
            run_id, status="failed", errors_json=_dump([message]), finished_at=_now()
        )
        store.set_song_status(song_id, "failed")
        store.update_job(job_id, "failed", error=message)
        traceback.print_exc()
    finally:
        store.close()


def _recognize_jianpu_best(image_path: str, *, work_dir: str):
    """Use local Dolce CLI OMR first, then Gemini Vision, then rule-based fallback."""
    fallback_warnings: list[str] = []
    if is_dolce_omr_available():
        try:
            dolce_result = recognize_jianpu_with_dolce(image_path, work_dir=work_dir)
            if dolce_result.song_score is not None:
                return dolce_result
        except Exception as exc:  # noqa: BLE001 - fall back cleanly
            fallback_warnings.append(f"Dolce 本地识谱暂不可用（{exc}），已自动切换备用引擎")
    if is_gemini_omr_enabled():
        try:
            gemini_result = recognize_jianpu_with_gemini(image_path, work_dir=work_dir)
            if gemini_result.song_score is not None:
                if fallback_warnings:
                    return replace(
                        gemini_result,
                        warnings=(*fallback_warnings, *gemini_result.warnings),
                    )
                return gemini_result
        except Exception as exc:  # noqa: BLE001 - network/quota errors fall back cleanly
            fallback_warnings.append(f"Gemini 视觉识谱暂不可用（{exc}），已自动切换为本地简谱引擎")
    local_result = recognize_jianpu(image_path, work_dir=work_dir)
    if fallback_warnings:
        return replace(
            local_result,
            warnings=(*fallback_warnings, *local_result.warnings),
        )
    return local_result


def _recognize(image_path: str, *, work_dir: str, kind: str):
    """Run the requested engine, with a jianpu fallback for auto mode."""
    if kind == "jianpu":
        return _recognize_jianpu_best(image_path, work_dir=work_dir)
    if kind == "staff":
        result = recognize_score(image_path, work_dir=work_dir)
        if result.song_score is None:
            result = replace(
                result,
                errors=(
                    *result.errors,
                    "没有识别到五线谱；如果图片是简谱，请选择“简谱”或“自动识别”",
                ),
            )
        return result

    staff = recognize_score(image_path, work_dir=work_dir)
    if staff.song_score is not None and staff.status is not RecognitionStatus.FAILED:
        return staff
    jianpu = _recognize_jianpu_best(image_path, work_dir=work_dir)
    if jianpu.song_score is None:
        return replace(
            staff,
            errors=(
                *staff.errors,
                "五线谱与简谱识别都没有得到可用乐谱，请检查图片清晰度和版式",
            ),
        )
    return replace(
        jianpu,
        warnings=(
            "五线谱识别未得到谱表，已自动改用简谱识别；请核对音高和节奏",
            *jianpu.warnings,
        ),
    )


def _score_issues(score) -> list[dict]:
    """Bar-level problems a non-expert should look at before arranging."""
    issues: list[dict] = []
    pickup_bars = {
        int(item["bar"])
        for item in (score.metadata.get("pickup_bars") or [])
        if isinstance(item, dict) and item.get("bar") is not None
    }
    all_notes = getattr(score, "all_notes", None) or getattr(score, "notes", ()) or ()
    all_rests = getattr(score, "rests", ()) or ()
    for measure in score.measures:
        signature = measure.time_signature or score.time_signature
        expected = signature.bar_beats
        is_pickup = measure.measure_number in pickup_bars
        if not is_pickup and abs(float(measure.duration) - float(expected)) > 1e-6:
            issues.append(
                {
                    "measure": measure.measure_number,
                    "kind": "measure_duration",
                    "message": (
                        f"第 {measure.measure_number} 小节时值为 {measure.duration:g} 拍，"
                        f"按 {signature.numerator}/{signature.denominator} 应为 {expected:g} 拍"
                    ),
                }
            )
        has_note = bool(measure.notes) or any(
            note.start_beat < measure.end_beat - 1e-6
            and note.end_beat > measure.start_beat + 1e-6
            for note in all_notes
        )
        has_rest = any(
            rest.start_beat < measure.end_beat - 1e-6
            and rest.end_beat > measure.start_beat + 1e-6
            for rest in all_rests
        )
        if not has_note and not has_rest:
            issues.append(
                {
                    "measure": measure.measure_number,
                    "kind": "empty_measure",
                    "message": f"第 {measure.measure_number} 小节没有识别到音符，请检查",
                }
            )
    return issues


def _recognised_staves(score) -> int:
    staves = {note.staff_id for note in score.all_notes}
    return len(staves) if staves else 0


_GRADE_ORDER = {"A": 0, "B": 1, "C": 2, "D": 3, "F": 4}


def _worse_grade(grade_a: str, grade_b: str) -> str:
    ra = _GRADE_ORDER.get(str(grade_a).upper(), 3)
    rb = _GRADE_ORDER.get(str(grade_b).upper(), 3)
    return grade_a if ra >= rb else grade_b


def _finalize_recognition_assessment(
    assessment,
    verification_report,
) -> tuple[str, bool, dict]:
    """Combine structural assessment with ScoreVerifier findings into final grade/review."""
    structure_grade = str(assessment.grade or "C").upper()
    quality = dict(assessment.quality_report or {})
    quality["structure_grade"] = structure_grade

    if verification_report is None:
        quality["verification_grade"] = structure_grade
        quality["final_grade"] = structure_grade
        return structure_grade, bool(assessment.manual_review_required), quality

    issues = list(getattr(verification_report, "issues", ()) or ())
    summary = getattr(verification_report, "summary", None)
    total_notes = int(getattr(summary, "total_notes", 0) or 0)

    error_count = sum(
        1 for it in issues if str(getattr(it.severity, "value", it.severity)).lower() == "error"
    )
    warning_count = sum(
        1 for it in issues if str(getattr(it.severity, "value", it.severity)).lower() == "warning"
    )

    if error_count >= 3 or (total_notes > 0 and (error_count + warning_count) / total_notes > 0.35):
        verification_grade = "C"
    elif error_count >= 1 or warning_count >= 1:
        verification_grade = "B"
    else:
        verification_grade = "A"

    final_grade = _worse_grade(structure_grade, verification_grade)
    manual_review_required = bool(
        assessment.manual_review_required
        or final_grade != "A"
        or error_count > 0
        or warning_count > 0
    )

    quality["verification_grade"] = verification_grade
    quality["final_grade"] = final_grade
    quality["verification_error_count"] = error_count
    quality["verification_warning_count"] = warning_count
    if summary is not None:
        quality["verification_summary"] = {
            "total_notes": total_notes,
            "normal_notes": int(getattr(summary, "normal_notes", 0) or 0),
            "duration_issues": int(getattr(summary, "duration_issues", 0) or 0),
            "pitch_issues": int(getattr(summary, "pitch_issues", 0) or 0),
            "octave_issues": int(getattr(summary, "octave_issues", 0) or 0),
            "structure_issues": int(getattr(summary, "structure_issues", 0) or 0),
            "auto_fixable_count": int(getattr(summary, "auto_fixable_count", 0) or 0),
            "high_confidence_count": int(getattr(summary, "high_confidence_count", 0) or 0),
        }

    return final_grade, manual_review_required, quality


def _dump(value: object) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, default=str)
