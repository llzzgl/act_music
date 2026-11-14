"""Score-image preprocessing, recognition and quality comparison."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from backend.music.pipeline import generate_from_image
from backend.omr.audiveris_engine import AudiverisError, find_audiveris_root
from backend.omr.image_preprocessor import ImagePreparationError, prepare_image
from backend.omr.quality import compare_scores, compare_with_reference
from backend.omr.recognition import RecognitionStatus, recognize_score

PROJECT_ROOT = Path(__file__).resolve().parents[2]
IMAGES = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "score_images"
MUSICXML = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml"
IMAGE = IMAGES / "c_major_basic-p1.png"
REFERENCE = MUSICXML / "c_major_basic.musicxml"


def _require_audiveris() -> None:
    try:
        find_audiveris_root()
    except AudiverisError as exc:
        pytest.skip(str(exc))


def test_prepare_image_keeps_one_page(work_dir: Path) -> None:
    prepared = prepare_image(IMAGE, work_dir)
    assert len(prepared.pages) == 1
    page = prepared.pages[0]
    assert page.exists() and page.suffix == ".png"
    with Image.open(page) as image:
        assert image.width > 300 and image.height > 100
    assert prepared.metadata["source_type"] == "image"


def test_prepare_image_upscales_small_input(work_dir: Path) -> None:
    small = work_dir / "small.png"
    canvas = Image.new("L", (400, 200), 255)
    for x in range(60, 340):
        for y in range(70, 110):
            canvas.putpixel((x, y), 0)
    canvas.save(small)
    prepared = prepare_image(small, work_dir / "out")
    with Image.open(prepared.pages[0]) as image:
        assert image.width >= 700
    assert any("upscaled" in warning for warning in prepared.warnings)


def test_prepare_image_rejects_unsupported_type(work_dir: Path) -> None:
    bad = work_dir / "score.txt"
    bad.write_text("not an image", encoding="utf-8")
    with pytest.raises(ImagePreparationError, match="unsupported input type"):
        prepare_image(bad, work_dir / "out")


def test_prepare_image_rejects_blank_page(work_dir: Path) -> None:
    blank = work_dir / "blank.png"
    Image.new("L", (1200, 800), 255).save(blank)
    with pytest.raises(ImagePreparationError, match="blank"):
        prepare_image(blank, work_dir / "out")


def test_recognize_clean_single_staff_image(work_dir: Path) -> None:
    _require_audiveris()
    result = recognize_score(IMAGE, work_dir=work_dir)
    assert result.status in (RecognitionStatus.OK, RecognitionStatus.PARTIAL)
    assert result.mxl_path is not None and result.mxl_path.exists()
    assert result.song_score is not None
    assert len(result.song_score.notes) == 8
    assert result.engine_version != "unknown"


def test_recognized_score_matches_reference(work_dir: Path) -> None:
    _require_audiveris()
    result = recognize_score(IMAGE, work_dir=work_dir)
    assert result.song_score is not None
    quality = compare_with_reference(REFERENCE, result.song_score)
    assert quality.note_recall >= 0.85
    assert quality.matched >= 7
    assert quality.key_match
    assert quality.time_signature_match


def test_quality_reports_missing_and_extra_notes(work_dir: Path) -> None:
    from backend.music.musicxml_parser import parse_musicxml

    reference = parse_musicxml(REFERENCE).song_score
    assert reference is not None
    dropped = reference.notes[-2:]
    changed = tuple(note for note in reference.notes if note not in dropped)
    from dataclasses import replace

    truncated = replace(reference, notes=changed)
    quality = compare_scores(truncated, reference)
    assert len(quality.extra) == 2
    assert quality.note_recall == 1.0
    assert quality.warnings


def test_generate_from_image_without_render(work_dir: Path) -> None:
    _require_audiveris()
    build = generate_from_image(
        IMAGE,
        pattern="arpeggio",
        render=False,
        midi_dir=work_dir / "midi",
        wav_dir=work_dir / "wav",
        work_dir=work_dir / "recognition",
    )
    assert Path(build.midi_path).exists()
    assert build.wav_path is None
    score = build.score
    assert score.total_bars == 10  # 4 intro + 2 body + 4 outro
    assert score.metadata["recognition_status"] in {"ok", "partial"}
    assert score.metadata["final_bar_repaired"] is True


def test_estimate_staff_count_separates_grand_staff() -> None:
    from backend.omr.image_preprocessor import estimate_staff_count

    assert estimate_staff_count(IMAGE).staves == 1
    assert estimate_staff_count(IMAGES / "grand_staff-p1.png").staves == 2


def test_grand_staff_bass_loss_requires_review(work_dir: Path) -> None:
    _require_audiveris()
    build = generate_from_image(
        IMAGES / "grand_staff-p1.png",
        pattern="block",
        render=False,
        midi_dir=work_dir / "midi",
        wav_dir=work_dir / "wav",
        work_dir=work_dir / "recognition",
    )
    recognition = build.score.metadata["recognition_result"]
    assert recognition.expected_staves == 2
    assert recognition.grade == "B"
    assert recognition.manual_review_required is True
    checks = {item["name"]: item for item in build.score.metadata["recognition_checks"]}
    assert checks["staff_expectation"]["status"] == "warn"
    assert "bass" in checks["staff_expectation"]["message"]


def test_image_cli_report_keeps_grade_and_warnings(work_dir: Path) -> None:
    _require_audiveris()
    import json
    import os
    import subprocess
    import sys

    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["TMP"] = str(work_dir / "tmp")
    env["TEMP"] = str(work_dir / "tmp")
    env["MPLCONFIGDIR"] = str(work_dir / "mpl")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.cli.main",
            "--image",
            str(IMAGE),
            "--reference",
            str(REFERENCE),
            "--pattern",
            "block",
            "--no-render",
            "--json",
            "--midi-dir",
            str(work_dir / "midi"),
            "--wav-dir",
            str(work_dir / "wav"),
            "--report-dir",
            str(work_dir / "reports"),
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    result = report["results"][0]
    assert result["recognition_grade"] == "B"
    assert result["manual_review_required"] is True
    assert result["recognition"]["grade"] == "B"
    assert result["evaluation"]["recognition_grade"] == "B"
    assert result["evaluation"]["manual_review_required"] is True
    assert any("note_recall" in warning for warning in result["evaluation"]["warnings"])
    stored = json.loads(Path(result["evaluation_path"]).read_text(encoding="utf-8"))
    assert stored["recognition_grade"] == "B"
    assert stored["manual_review_required"] is True
    assert stored["recognition_checks"]
