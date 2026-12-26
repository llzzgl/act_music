"""RapidOCR-based semantic digit locator for Jianpu score patches.

Separates semantic digit localization (OCR: 0-7 digits, ignoring lyrics/text)
from local visual symbol detection (OpenCV: octave dots, underlines, dots/dashes).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Callable

from backend.models.score_verification import VisualBBox

_JIANPU_TOKEN_RE = re.compile(r"^[0-7\s\-_.]+$")
_DIGIT_RE = re.compile(r"[0-7]")

_OCR_LOCK = threading.Lock()
_CACHED_ENGINE: Any | None = None


@dataclass(frozen=True)
class OcrDigitBox:
    """Single Jianpu digit recognized by OCR with full-image bounding box."""

    digit: str
    bbox: VisualBBox
    confidence: float
    raw_text: str = ""


def _get_default_rapid_ocr() -> Any | None:
    """Lazily initialize the shared RapidOCR ONNXRuntime engine."""
    global _CACHED_ENGINE
    if _CACHED_ENGINE is not None:
        return _CACHED_ENGINE
    with _OCR_LOCK:
        if _CACHED_ENGINE is not None:
            return _CACHED_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _CACHED_ENGINE = RapidOCR()
            return _CACHED_ENGINE
        except Exception:
            return None


def _quad_to_xywh(quad: Any) -> tuple[float, float, float, float] | None:
    try:
        xs = [float(pt[0]) for pt in quad]
        ys = [float(pt[1]) for pt in quad]
    except (TypeError, ValueError, IndexError):
        return None
    if not xs or not ys:
        return None
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1 - x0, y1 - y0


def parse_jianpu_ocr_detections(
    raw_results: list[Any] | None,
    *,
    x_offset: float = 0.0,
    y_offset: float = 0.0,
    pad_x: float = 0.0,
    pad_y: float = 0.0,
    min_confidence: float = 0.35,
    patch_width: float | None = None,
    patch_height: float | None = None,
) -> list[OcrDigitBox]:
    """Filter RapidOCR outputs down to Jianpu digits (0-7) and split multi-digit tokens.

    Tokens containing lyrics, letters, or non-Jianpu digits (8/9) are rejected so
    text interference is never misbound as a musical note box.
    """
    if not raw_results:
        return []

    digit_boxes: list[OcrDigitBox] = []
    for item in raw_results:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        quad, text, score = item[0], str(item[1] or "").strip(), item[2]
        if not text:
            continue
        try:
            conf = float(score)
        except (TypeError, ValueError):
            continue
        if conf < min_confidence:
            continue
        if not _JIANPU_TOKEN_RE.match(text):
            continue
        digits = _DIGIT_RE.findall(text)
        if not digits:
            continue

        rect = _quad_to_xywh(quad)
        if rect is None:
            continue
        rx, ry, rw, rh = rect
        local_x = rx - pad_x
        local_y = ry - pad_y
        if patch_width is not None:
            local_x2 = min(patch_width, local_x + rw)
            local_x = max(0.0, local_x)
            rw = local_x2 - local_x
        if patch_height is not None:
            local_y2 = min(patch_height, local_y + rh)
            local_y = max(0.0, local_y)
            rh = local_y2 - local_y
        if rw <= 1.0 or rh <= 1.0:
            continue

        # Distribute width evenly across digits inside a pure multi-digit OCR span
        compact_len = max(1, len(text.replace(" ", "")))
        slot_w = rw / float(compact_len)
        col_idx = 0
        for ch in text:
            if ch == " ":
                continue
            if "0" <= ch <= "7":
                dx = x_offset + local_x + col_idx * slot_w
                dy = y_offset + local_y
                digit_boxes.append(
                    OcrDigitBox(
                        digit=ch,
                        bbox=VisualBBox(
                            x=round(dx, 2),
                            y=round(dy, 2),
                            width=round(max(2.0, slot_w), 2),
                            height=round(rh, 2),
                        ),
                        confidence=round(min(1.0, max(0.0, conf)), 3),
                        raw_text=text,
                    )
                )
            col_idx += 1

    digit_boxes.sort(key=lambda d: (d.bbox.x, d.bbox.y))
    return digit_boxes


class JianpuOcrLocator:
    """Locate Jianpu digit bounding boxes inside a bar patch using RapidOCR."""

    def __init__(
        self,
        *,
        ocr_runner: Callable[[Any], list[Any] | None] | None = None,
        min_confidence: float = 0.35,
    ) -> None:
        self._ocr_runner = ocr_runner
        self.min_confidence = min_confidence

    def _run_ocr(self, image_patch: Any) -> list[Any] | None:
        if self._ocr_runner is not None:
            return self._ocr_runner(image_patch)
        engine = _get_default_rapid_ocr()
        if engine is None:
            return None
        try:
            result, _elapsed = engine(image_patch)
            return result
        except Exception:
            return None

    def recognize_digits_in_bar(
        self,
        bar_img: Any,
        *,
        x_offset: float,
        y_offset: float,
    ) -> list[OcrDigitBox]:
        """Run OCR on a bar image patch (grayscale or BGR) with white border padding."""
        if bar_img is None:
            return []
        try:
            import cv2  # type: ignore
        except Exception:
            return []

        h, w = bar_img.shape[:2]
        if h < 8 or w < 8:
            return []

        pad = max(12, int(min(h, w) * 0.25))
        if len(bar_img.shape) == 2:
            bgr = cv2.cvtColor(bar_img, cv2.COLOR_GRAY2BGR)
        else:
            bgr = bar_img
        padded = cv2.copyMakeBorder(
            bgr,
            pad,
            pad,
            pad,
            pad,
            cv2.BORDER_CONSTANT,
            value=(255, 255, 255),
        )
        raw = self._run_ocr(padded)
        return parse_jianpu_ocr_detections(
            raw,
            x_offset=x_offset,
            y_offset=y_offset,
            pad_x=float(pad),
            pad_y=float(pad),
            min_confidence=self.min_confidence,
            patch_width=float(w),
            patch_height=float(h),
        )
