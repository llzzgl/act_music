"""Unit tests for RapidOCR Jianpu semantic digit locator and VisualValidator integration."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from backend.models.song_score import Measure, MusicNote, SongScore, TempoMark, TimeSignature
from backend.omr.jianpu_ocr import JianpuOcrLocator, parse_jianpu_ocr_detections
from backend.omr.visual_validator import VisualValidator


def test_parse_jianpu_ocr_filters_lyrics_and_splits_digits():
    raw = [
        # Valid single digit
        ([[20, 30], [36, 30], [36, 60], [20, 60]], "1", 0.96),
        # Chinese lyric line must be ignored
        ([[10, 80], [90, 80], [90, 100], [10, 100]], "我和你", 0.99),
        # Invalid digits (8/9) must be ignored
        ([[100, 30], [120, 30], [120, 60], [100, 60]], "8", 0.98),
        # Pure multi-digit token split across horizontal span
        ([[60, 30], [120, 30], [120, 60], [60, 60]], "2 3 5", 0.88),
        # Low-confidence token filtered out
        ([[140, 30], [156, 30], [156, 60], [140, 60]], "6", 0.20),
    ]
    boxes = parse_jianpu_ocr_detections(
        raw,
        x_offset=10.0,
        y_offset=5.0,
        pad_x=10.0,
        pad_y=5.0,
        min_confidence=0.35,
        patch_width=200.0,
        patch_height=120.0,
    )
    assert [b.digit for b in boxes] == ["1", "2", "3", "5"]
    assert boxes[0].bbox.x == 20.0
    assert boxes[0].bbox.y == 30.0
    assert boxes[0].confidence == 0.96
    # Split token preserves left-to-right ordering
    assert boxes[1].bbox.x < boxes[2].bbox.x < boxes[3].bbox.x


def _make_simple_bar_image(path: Path) -> None:
    img = np.full((120, 260), 255, dtype=np.uint8)
    # Left & right barlines
    cv2.line(img, (15, 10), (15, 110), 0, 2)
    cv2.line(img, (245, 10), (245, 110), 0, 2)
    # Digit 1 (left) with an octave dot above
    cv2.rectangle(img, (60, 42), (74, 74), 0, -1)
    cv2.circle(img, (67, 26), 3, 0, -1)
    # Digit 2 (right) with an underline below
    cv2.rectangle(img, (160, 42), (176, 74), 0, -1)
    cv2.line(img, (156, 84), (180, 84), 0, 3)
    cv2.imwrite(str(path), img)


def _make_two_note_score() -> SongScore:
    ts = TimeSignature(numerator=4, denominator=4)
    notes = (
        MusicNote(pitch=72, start_beat=0.0, duration=1.0),
        MusicNote(pitch=62, start_beat=1.0, duration=0.5),
    )
    m = Measure(measure_number=1, start_beat=0.0, duration=4.0, time_signature=ts, notes=notes)
    return SongScore(
        song_id="ocr-test",
        title="OCR Test",
        key="C major",
        time_signature=ts,
        tempo=120.0,
        tempo_map=(TempoMark(beat=0.0, bpm=120.0),),
        measures=(m,),
        notes=notes,
        sections=(),
        chords=(),
        tracks=(),
        arrangement=None,
        metadata={"source_type": "jianpu"},
    )


def test_visual_validator_uses_ocr_boxes_with_calibrated_confidence(tmp_path: Path):
    img_path = tmp_path / "bar.png"
    _make_simple_bar_image(img_path)
    score = _make_two_note_score()

    def fake_runner(padded_img):
        ph, pw = padded_img.shape[:2]
        # Compute border padding used by JianpuOcrLocator for (100x230) patch
        pad = max(12, int(min(100, 230) * 0.25))
        return [
            ([[pad + 45, pad + 32], [pad + 59, pad + 32], [pad + 59, pad + 64], [pad + 45, pad + 64]], "1", 0.90),
            ([[pad + 145, pad + 32], [pad + 161, pad + 32], [pad + 161, pad + 64], [pad + 145, pad + 64]], "2", 0.80),
            # Lyric noise ignored
            ([[pad + 40, pad + 82], [pad + 180, pad + 82], [pad + 180, pad + 98], [pad + 40, pad + 98]], "测试歌词", 0.99),
        ]

    validator = VisualValidator(ocr_locator=JianpuOcrLocator(ocr_runner=fake_runner))
    ev = validator.extract(score, image_path=img_path)

    assert (1, 0) in ev and (1, 1) in ev
    assert ev[(1, 0)].source_method == "ocr_symbol_box"
    assert ev[(1, 0)].confidence == round(0.90 * 0.90, 3)
    assert ev[(1, 1)].confidence == round(0.80 * 0.90, 3)
    assert ev[(1, 0)].octave_dots_above >= 1
    assert ev[(1, 1)].underline_count >= 1


def test_visual_validator_falls_back_honestly_on_mismatch(tmp_path: Path):
    img_path = tmp_path / "bar_mismatch.png"
    _make_simple_bar_image(img_path)
    score = _make_two_note_score()

    # OCR returns 1 digit (mismatch) and CC won't match cleanly if we make a 3-note score
    ts = TimeSignature(numerator=4, denominator=4)
    three_notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=1.0),
        MusicNote(pitch=62, start_beat=1.0, duration=1.0),
        MusicNote(pitch=64, start_beat=2.0, duration=1.0),
    )
    m = Measure(measure_number=1, start_beat=0.0, duration=4.0, time_signature=ts, notes=three_notes)
    score3 = SongScore(
        song_id="ocr-mismatch",
        title="OCR Mismatch",
        key="C major",
        time_signature=ts,
        tempo=120.0,
        tempo_map=(TempoMark(beat=0.0, bpm=120.0),),
        measures=(m,),
        notes=three_notes,
        sections=(),
        chords=(),
        tracks=(),
        arrangement=None,
        metadata={"source_type": "jianpu"},
    )
    validator = VisualValidator(ocr_locator=JianpuOcrLocator(ocr_runner=lambda _img: []))
    ev = validator.extract(score3, image_path=img_path)
    assert ev[(1, 0)].source_method == "localization_mismatch"
    assert ev[(1, 0)].digit_box is None
    assert ev[(1, 0)].octave_dot_status == "unknown"
