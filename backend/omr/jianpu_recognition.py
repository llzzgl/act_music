"""Rule-based recognition of printed jianpu (numbered musical notation).

The recognizer is deliberately split into two layers:

* :class:`JianpuLayout` finds text lines, barlines, note glyphs, octave dots,
  duration dots, underlines and dashes with OpenCV connected components.
* :class:`JianpuParser` turns that geometry into musical events and a
  :class:`~backend.models.song_score.SongScore`.

Digit labels come from RapidOCR's recognition-only mode.  OCR is an optional
dependency: layout tests can inject a different :class:`DigitReader`, and the
core parser is pure Python.  OCR is not asked to understand jianpu grammar; it
only names one glyph at a time, and deterministic rules do everything else.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from backend.models.chord_event import ChordEvent, ChordSource
from backend.models.song_score import (
    VOICE_RIGHT,
    ArrangementConfig,
    KeySignatureEvent,
    Measure,
    MusicNote,
    Part,
    Rest,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
    with_measure_notes,
)
from backend.music.theory import (
    key_fifths,
    parse_chord_symbol,
    parse_key_name,
    pitch_class,
)

logger = logging.getLogger(__name__)

JIANPU_ENGINE = "rule_based_jianpu"
JIANPU_ENGINE_VERSION = "0.1.0"
DEFAULT_BASE_OCTAVE = 3
DEFAULT_TEMPO = 80.0
DEFAULT_TIME_SIGNATURE = TimeSignature(4, 4)

#: Scale steps in semitones for a major scale, indexed by jianpu degree - 1.
MAJOR_STEPS = (0, 2, 4, 5, 7, 9, 11)

#: OCR routinely confuses these glyphs with a jianpu degree.  The mapping is
#: applied only after the left-edge notch test below has had a chance to
#: separate 3 from 6.
_LABEL_ALIASES = {
    "a": "4",
    "A": "4",
    "S": "5",
    "s": "5",
    "T": "7",
    "t": "7",
    "Z": "2",
    "z": "2",
    "i": "1",
    "I": "1",
    "l": "1",
    "!": "1",
    "|": "1",
    "O": "0",
    "o": "0",
    "Q": "0",
    "D": "0",
}

_AMBIGUOUS_36 = frozenset({"3", "6", "8", "B", "b", "G", "g"})


class JianpuRecognitionError(ValueError):
    """Raised when the image cannot be interpreted as a jianpu score."""


class DigitReader(Protocol):
    """Recognise the digit drawn inside a binary glyph mask."""

    def read(self, mask: np.ndarray) -> tuple[str, float]:
        """Return ``(label, confidence)``; label may be empty on failure."""


# ---------------------------------------------------------------------------
# Geometry


@dataclass
class _Glyph:
    kind: str  # "digit", "dot", "line"
    x: int
    y: int
    w: int
    h: int
    label: str = ""
    confidence: float = 0.0
    notch: int = 0
    high_dots: int = 0
    low_dots: int = 0
    dotted: bool = False
    underlines: int = 0
    dashes: int = 0

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


@dataclass(frozen=True)
class _BarSpan:
    bar_number: int
    x0: float
    x1: float


@dataclass
class _System:
    barlines: list[_Glyph]
    digits: list[_Glyph]
    dots: list[_Glyph]
    lines: list[_Glyph]
    cy: float
    bar_height: float
    width: int

    @property
    def spans(self) -> list[_BarSpan]:
        raw_xs = sorted(bar.cx for bar in self.barlines)
        if not raw_xs:
            return []
        # Cluster double/repeat barlines (||, ||:, :||) into a single boundary
        cluster_gap = max(14.0, self.bar_height * 0.42)
        clusters: list[list[float]] = []
        for x in raw_xs:
            if not clusters or x - clusters[-1][-1] > cluster_gap:
                clusters.append([x])
            else:
                clusters[-1].append(x)
        xs = [round(sum(c) / len(c), 1) for c in clusters]
        # Jianpu systems do not always start with a barline: the first measure
        # can begin at the left margin.  Likewise a final note may sit after the
        # last barline (e.g. a closing note without a trailing barline).
        if self.digits and min(digit.cx for digit in self.digits) < xs[0] - 1:
            xs.insert(0, 0.0)
        if self.digits and max(digit.cx for digit in self.digits) > xs[-1] + 1:
            xs.append(float(self.width))
        min_span_w = max(12.0, self.bar_height * 0.40)
        spans: list[_BarSpan] = []
        for index in range(len(xs) - 1):
            x0, x1 = xs[index], xs[index + 1]
            if x1 - x0 < min_span_w:
                continue
            spans.append(_BarSpan(len(spans) + 1, x0, x1))
        return spans


def _otsu_ink(image_bgr: np.ndarray) -> np.ndarray:
    """Return a boolean ink mask (True = black) using Otsu's threshold."""
    import cv2

    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )
    return binary > 0


def _components(mask: np.ndarray) -> list[_Glyph]:
    import cv2

    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=8
    )
    glyphs: list[_Glyph] = []
    for index in range(1, count):
        x, y, width, height, area = (int(v) for v in stats[index])
        if area < 3 or width < 1 or height < 1:
            continue
        kind = "digit" if width >= 4 and height >= 9 else "small"
        glyphs.append(_Glyph(kind=kind, x=x, y=y, w=width, h=height))
    return glyphs


def _left_notch(mask: np.ndarray, glyph: _Glyph, *, rows: int = 9) -> int:
    """Measure the indentation of the glyph's left edge in its middle.

    The font used by the reference score draws ``3`` with a notch on the left
    side, while ``6`` has a nearly continuous left edge.  The feature is
    resolution independent because it is expressed in glyph-local pixels and
    only compared with a small threshold.
    """
    y0 = glyph.y + round(glyph.h * 0.45)
    y1 = glyph.y + round(glyph.h * 0.62)
    y0 = max(glyph.y, min(y0, glyph.y + glyph.h - 1))
    y1 = max(y0 + 1, min(y1, glyph.y + glyph.h))
    values: list[int] = []
    for y in range(y0, y1):
        xs = np.flatnonzero(mask[y, glyph.x : glyph.x + glyph.w])
        if xs.size:
            values.append(int(xs[0]))
    if not values:
        return glyph.w
    # The middle of a 3 is pinched; a 6 keeps a continuous left edge.  Use the
    # median so a single anti-aliased row cannot flip the decision.
    return int(np.median(values))


def _group_lines_by_y(lines: Sequence[_Glyph], tolerance: float) -> list[float]:
    centres: list[float] = []
    for line in sorted(lines, key=lambda item: item.cy):
        if not centres or abs(line.cy - centres[-1]) > tolerance:
            centres.append(line.cy)
    return centres


def _merge_horizontal_lines(lines: list[_Glyph], *, max_gap: float) -> list[_Glyph]:
    """Merge collinear pieces broken by anti-aliasing or a thin gap."""
    merged: list[_Glyph] = []
    for line in sorted(lines, key=lambda item: (round(item.cy), item.x)):
        target = None
        for candidate in merged:
            if abs(candidate.cy - line.cy) <= 2.0 and line.x >= candidate.x - 1:
                gap = line.x - candidate.right
                if gap <= max_gap:
                    target = candidate
                    break
        if target is None:
            merged.append(replace(line))
        else:
            right = max(target.right, line.right)
            top = min(target.y, line.y)
            bottom = max(target.bottom, line.bottom)
            target.x = min(target.x, line.x)
            target.y = top
            target.w = right - target.x
            target.h = bottom - top
    return merged


def _classify_components(
    glyphs: Sequence[_Glyph], *, width: int, height: int
) -> tuple[list[_Glyph], list[_Glyph], list[_Glyph], list[_Glyph]]:
    """Split components into barlines, lines, digits and small dots."""
    min_bar_h = max(18.0, height * 0.012)
    max_bar_w = max(4.0, width * 0.005)
    min_line_w = max(8.0, width * 0.006)

    barlines: list[_Glyph] = []
    lines: list[_Glyph] = []
    digits: list[_Glyph] = []
    small: list[_Glyph] = []

    for glyph in glyphs:
        if (
            glyph.h >= min_bar_h
            and glyph.w <= max_bar_w
            and glyph.h / max(glyph.w, 1) >= 6
        ):
            glyph.kind = "barline"
            barlines.append(glyph)
        elif glyph.h <= max(6.0, height * 0.004) and glyph.w >= min_line_w:
            glyph.kind = "line"
            lines.append(glyph)
        elif glyph.h >= 9 and glyph.w >= 4:
            glyph.kind = "digit"
            digits.append(glyph)
        elif glyph.h <= max(10.0, height * 0.008) and glyph.w <= max(
            10.0, height * 0.008
        ):
            glyph.kind = "small"
            small.append(glyph)
    return barlines, lines, digits, small


def _find_systems(
    barlines: list[_Glyph], *, image_width: int
) -> list[list[_Glyph]]:
    if not barlines:
        return []
    heights = sorted(bar.h for bar in barlines)
    median_h = heights[len(heights) // 2]
    tolerance = max(8.0, median_h * 0.30)
    groups: list[list[_Glyph]] = []
    for bar in sorted(barlines, key=lambda item: item.cy):
        if not groups or abs(bar.cy - _mean_cy(groups[-1])) > tolerance:
            groups.append([bar])
        else:
            groups[-1].append(bar)
    candidates = [group for group in groups if len(group) >= 2]
    if not candidates:
        return []
    group_heights = sorted(sum(b.h for b in g) / len(g) for g in candidates)
    ref_h = group_heights[int(len(group_heights) * 0.65)]
    return [
        group
        for group in candidates
        if (sum(b.h for b in group) / len(group)) >= ref_h * 0.65
    ]


def _mean_cy(items: Sequence[_Glyph]) -> float:
    return sum(item.cy for item in items) / len(items)


# ---------------------------------------------------------------------------
# OCR


class RapidOCRDigitReader:
    """Thin wrapper around RapidOCR's recognition-only mode.

    The model is loaded lazily so importing this module never requires OCR.  A
    single digit is upscaled and padded, which is important: the detection model
    merges a whole jianpu line into one text box, while the recogniser is
    accurate on an isolated glyph.
    """

    def __init__(self, *, scale: int = 4, padding: int = 24) -> None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise JianpuRecognitionError(
                "RapidOCR is required for jianpu digit recognition. "
                "Install it with `pip install rapidocr-onnxruntime onnxruntime` "
                "(or `pip install -r backend/requirements.txt`)."
            ) from exc
        self._engine = RapidOCR()
        self._scale = scale
        self._padding = padding

    def read(self, mask: np.ndarray) -> tuple[str, float]:
        import cv2

        image = np.where(mask, 0, 255).astype(np.uint8)
        image = cv2.resize(
            image,
            None,
            fx=self._scale,
            fy=self._scale,
            interpolation=cv2.INTER_CUBIC,
        )
        image = cv2.copyMakeBorder(
            image,
            self._padding,
            self._padding,
            self._padding,
            self._padding,
            cv2.BORDER_CONSTANT,
            value=255,
        )
        result = self._engine(
            cv2.cvtColor(image, cv2.COLOR_GRAY2BGR),
            use_det=False,
            use_cls=False,
            use_rec=True,
        )
        items = result[0] if isinstance(result, tuple) else result
        if not items:
            return "", 0.0
        first = items[0]
        if len(first) >= 3:  # detection + recognition: [box, text, score]
            text, score = first[1], first[2]
        else:  # recognition only: [text, score]
            text, score = first[0], first[1]
        cleaned = re.sub(r"[^0-9A-Za-z]", "", str(text))
        return cleaned, float(score)

    def read_text(self, image_bgr: np.ndarray) -> tuple[str, float]:
        """Recognition-only OCR for one tightly cropped chord label."""
        import cv2

        image = cv2.resize(
            image_bgr,
            None,
            fx=self._scale,
            fy=self._scale,
            interpolation=cv2.INTER_CUBIC,
        )
        image = cv2.copyMakeBorder(
            image,
            self._padding,
            self._padding,
            self._padding,
            self._padding,
            cv2.BORDER_CONSTANT,
            value=(255, 255, 255),
        )
        result = self._engine(
            image,
            use_det=False,
            use_cls=False,
            use_rec=True,
        )
        items = result[0] if isinstance(result, tuple) else result
        if not items:
            return "", 0.0
        first = items[0]
        if len(first) >= 3:
            return str(first[1]).strip(), float(first[2])
        return str(first[0]).strip(), float(first[1])

    def read_lines(self, image_bgr: np.ndarray) -> list[tuple[str, float]]:
        """Run full OCR (detection + recognition) and return text lines."""
        return [(text, score) for text, score, _box in self.read_line_boxes(image_bgr)]

    def read_line_boxes(
        self, image_bgr: np.ndarray
    ) -> list[tuple[str, float, tuple[float, float, float, float]]]:
        """Run full OCR and return ``(text, score, (x0, y0, x1, y1))`` records."""
        result = self._engine(image_bgr)
        items = result[0] if isinstance(result, tuple) else result
        lines: list[tuple[str, float, tuple[float, float, float, float]]] = []
        for item in items or []:
            if len(item) < 3:
                continue
            box, text, score = item[0], str(item[1]).strip(), float(item[2])
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            lines.append((text, score, (min(xs), min(ys), max(xs), max(ys))))
        return lines


# ---------------------------------------------------------------------------
# Layout + parsing


@dataclass
class JianpuLayout:
    image: np.ndarray
    systems: list[_System]
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def from_image(
        cls, image_bgr: np.ndarray, *, reader: DigitReader | None = None
    ) -> JianpuLayout:
        import cv2

        gray = (
            cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
            if image_bgr.ndim == 3
            else image_bgr
        )
        mask = _otsu_ink(image_bgr)
        height, width = mask.shape[:2]
        glyphs = _components(mask)
        barlines, lines, digit_candidates, small = _classify_components(
            glyphs, width=width, height=height
        )
        system_bars = _find_systems(barlines, image_width=width)
        if not system_bars:
            raise JianpuRecognitionError(
                "no jianpu systems found: the image needs at least two barlines "
                "spanning a text line"
            )

        warnings: list[str] = []
        systems: list[_System] = []
        for bars in system_bars:
            cy = _mean_cy(bars)
            bar_h = sum(bar.h for bar in bars) / len(bars)
            min_digit_h = max(12.0, bar_h * 0.35)
            max_digit_h = max(min_digit_h + 1, bar_h * 0.68)
            max_digit_w = max(6.0, bar_h * 0.75)
            digits = [
                glyph
                for glyph in digit_candidates
                if abs(glyph.cy - cy) <= bar_h * 0.42
                and min_digit_h <= glyph.h <= max_digit_h
                and glyph.w <= max_digit_w
            ]
            if len(digits) < 2:
                warnings.append(
                    f"system at y={cy:.0f}: only {len(digits)} note glyph(s) found"
                )
                continue

            # Recover faint 1px-wide gray barlines missed by Otsu thresholding
            band_y0 = max(0, round(cy - 0.44 * bar_h))
            band_y1 = min(height, round(cy + 0.44 * bar_h))
            if band_y1 - band_y0 >= 12:
                col_ratio = np.mean(gray[band_y0:band_y1, :] < 215, axis=0)
                min_gap = max(14.0, bar_h * 0.42)
                x = 0
                while x < width:
                    if col_ratio[x] >= 0.82:
                        x_end = x + 1
                        while x_end < width and col_ratio[x_end] >= 0.82:
                            x_end += 1
                        run_w = x_end - x
                        run_cx = x + run_w / 2.0
                        if (
                            1 <= run_w <= 4
                            and not any(abs(b.cx - run_cx) <= min_gap for b in bars)
                            and not any(d.x - 1 <= run_cx <= d.right + 1 for d in digits)
                        ):
                            bars.append(
                                _Glyph(
                                    kind="barline",
                                    x=x,
                                    y=band_y0,
                                    w=run_w,
                                    h=band_y1 - band_y0,
                                )
                            )
                        x = x_end
                    else:
                        x += 1

            dots = [
                glyph
                for glyph in small
                if abs(glyph.cy - cy) <= bar_h * 0.65
                and glyph.w <= max(8.0, bar_h * 0.22)
                and glyph.h <= max(8.0, bar_h * 0.22)
            ]
            # Split vertically touching double octave dots (e.g. w=4..5, h=10)
            for glyph in digit_candidates:
                if (
                    abs(glyph.cy - cy) <= bar_h * 0.65
                    and glyph.w <= max(8.0, bar_h * 0.22)
                    and glyph.h < min_digit_h
                    and glyph.h >= glyph.w * 1.4
                ):
                    half_h = max(2, glyph.h // 2)
                    dots.append(_Glyph(kind="small", x=glyph.x, y=glyph.y, w=glyph.w, h=half_h))
                    dots.append(_Glyph(kind="small", x=glyph.x, y=glyph.y + half_h, w=glyph.w, h=glyph.h - half_h))

            # Filter out repeat-sign colon dots (:) adjacent to barlines
            repeat_dots: set[int] = set()
            bar_gap = max(16.0, bar_h * 0.45)
            for i, d1 in enumerate(dots):
                if not any(abs(b.cx - d1.cx) <= bar_gap for b in bars):
                    continue
                for j, d2 in enumerate(dots):
                    if i >= j:
                        continue
                    if (
                        abs(d1.cx - d2.cx) <= 3.0
                        and 4.0 <= abs(d1.cy - d2.cy) <= bar_h * 0.45
                    ):
                        repeat_dots.add(i)
                        repeat_dots.add(j)
            if repeat_dots:
                dots = [d for idx_d, d in enumerate(dots) if idx_d not in repeat_dots]

            # The same component can be both small and line-ish; remove dots
            # that overlap a digit's bounding box.
            digits = [
                glyph
                for glyph in digits
                if not any(
                    glyph.x < dot.x < glyph.right
                    and glyph.y < dot.y < glyph.bottom
                    for dot in dots
                )
            ]

            local_lines = [
                glyph
                for glyph in lines
                if abs(glyph.cy - cy) <= bar_h * 0.62
            ]
            # Include flat horizontal fragments (broken underlines) before merging
            line_frags = [
                glyph
                for glyph in small
                if abs(glyph.cy - cy) <= bar_h * 0.62
                and glyph.h <= max(4.0, bar_h * 0.12)
                and glyph.w >= 3
                and glyph.w >= glyph.h * 1.5
            ]
            merged_all = _merge_horizontal_lines(
                local_lines + line_frags, max_gap=max(4.0, bar_h * 0.12)
            )
            min_line_w = max(8.0, width * 0.006)
            merged = [g for g in merged_all if g.w >= min_line_w]
            if line_frags and merged:
                dots = [
                    d
                    for d in dots
                    if not any(
                        m.x - 1 <= d.cx <= m.right + 1 and abs(d.cy - m.cy) <= 2.5
                        for m in merged
                    )
                ]

            for glyph in digits:
                if reader is not None:
                    crop = np.zeros((glyph.h, glyph.w), dtype=bool)
                    crop[:, :] = mask[
                        glyph.y : glyph.y + glyph.h,
                        glyph.x : glyph.x + glyph.w,
                    ]
                    label, confidence = reader.read(crop)
                    glyph.notch = _left_notch(mask, glyph)
                    glyph.label = _correct_label(
                        label,
                        confidence,
                        notch=glyph.notch,
                        holes=_hole_count(mask, glyph),
                    )
                    glyph.confidence = confidence
                else:
                    glyph.label = "?"
                    glyph.confidence = 0.0
                    glyph.notch = _left_notch(mask, glyph)

            if reader is not None:
                valid_digits = [
                    g for g in digits if g.label in {"0", "1", "2", "3", "4", "5", "6", "7"}
                ]
                if len(valid_digits) < 2:
                    warnings.append(
                        f"system at y={cy:.0f}: skipped (no valid note digits)"
                    )
                    continue

            system = _System(
                barlines=bars,
                digits=sorted(digits, key=lambda item: item.cx),
                dots=dots,
                lines=merged,
                cy=cy,
                bar_height=bar_h,
                width=width,
            )
            _assign_dots(system, warnings)
            _assign_underlines(system, warnings, mask=mask)
            systems.append(system)

        if not systems:
            raise JianpuRecognitionError(
                "jianpu systems were found, but no system contained note glyphs"
            )
        return cls(image=image_bgr, systems=systems, warnings=warnings)


def _hole_count(mask: np.ndarray, glyph: _Glyph) -> int:
    """Count fully enclosed white regions inside a glyph mask.

    A 6 has two counters (upper and lower bowls) while a 4 normally has one.
    This resolves the low-confidence 4/6 confusion that the left-notch feature
    cannot see.
    """
    crop = mask[glyph.y : glyph.y + glyph.h, glyph.x : glyph.x + glyph.w]
    if crop.size == 0:
        return 0
    import cv2

    inverse = (~crop).astype(np.uint8)
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(inverse, 8)
    holes = 0
    for index in range(1, count):
        x, y, width, height, area = stats[index]
        if x > 0 and y > 0 and x + width < crop.shape[1] and y + height < crop.shape[0] and area >= 2:
            holes += 1
    return holes


def _correct_label(
    label: str, confidence: float, *, notch: int, holes: int = 0
) -> str:
    text = (label or "").strip()
    if text in _AMBIGUOUS_36:
        return "3" if notch >= 2 else "6"
    if text in {"4", "a", "A"} and holes >= 2:
        return "6"
    if text == "0" and confidence < 0.70:
        return "3" if notch >= 2 else "6"
    if text in _LABEL_ALIASES:
        return _LABEL_ALIASES[text]
    if text in "01234567" and len(text) == 1:
        return text
    return text


def _assign_dots(system: _System, warnings: list[str]) -> None:
    for dot in sorted(system.dots, key=lambda item: item.cy):
        candidates: list[tuple[float, _Glyph, str]] = []
        for digit in system.digits:
            # Right-side duration dot: sits to the right of the digit in its lower half
            if dot.cx > digit.right - 1:
                right_gap = dot.x - digit.right
                in_lower_half = (
                    digit.y + digit.h * 0.25
                    <= dot.cy
                    <= digit.y + digit.h * 1.15
                )
                max_dot_gap = max(8.0, 0.9 * digit.w, 0.35 * system.bar_height)
                if in_lower_half and right_gap <= max_dot_gap:
                    candidates.append((right_gap, digit, "dot"))
                continue

            # High/low octave dots must be compact, roundish, and horizontally centered
            is_roundish = dot.w <= max(5, round(dot.h * 1.55)) and dot.h <= max(
                6, round(dot.w * 1.55)
            )
            centered = is_roundish and abs(dot.cx - digit.cx) <= max(
                2.5, 0.50 * digit.w
            )
            if centered and dot.cy < digit.cy:
                gap = digit.y - dot.cy
                if 0 <= gap <= max(12.0, 0.85 * digit.h):
                    candidates.append((gap, digit, "high"))
            elif centered and dot.cy > digit.cy:
                gap = dot.cy - digit.bottom
                if 0 <= gap <= max(12.0, 0.85 * digit.h):
                    candidates.append((gap, digit, "low"))
        if not candidates:
            warnings.append(
                f"unassigned dot at ({dot.cx:.0f},{dot.cy:.0f})"
            )
            continue
        _penalty, digit, kind = min(candidates, key=lambda item: item[0])
        if kind == "high":
            digit.high_dots = min(2, digit.high_dots + 1)
        elif kind == "low":
            digit.low_dots = min(2, digit.low_dots + 1)
        else:
            digit.dotted = True


def _assign_underlines(
    system: _System, warnings: list[str], *, mask: np.ndarray | None = None
) -> None:
    for digit in system.digits:
        layers = 0
        seen: list[float] = []
        for line in system.lines:
            if not (line.x - 1 <= digit.cx <= line.right + 1):
                continue
            if not (
                digit.bottom - 2 <= line.y <= digit.bottom + 0.55 * system.bar_height
            ):
                continue
            if any(abs(line.cy - seen_cy) <= 2.5 for seen_cy in seen):
                continue
            seen.append(line.cy)
            layers += 1
        profile_layers = 0
        if mask is not None:
            y0 = max(0, digit.bottom + 1)
            y1 = min(mask.shape[0], round(digit.bottom + 0.55 * system.bar_height))
            x0 = max(0, digit.x)
            x1 = min(mask.shape[1], digit.right)
            if y1 > y0 and x1 > x0:
                row_cov = np.mean(mask[y0:y1, x0:x1], axis=1)
                in_band = False
                for val in row_cov:
                    if val >= 0.45 and not in_band:
                        profile_layers += 1
                        in_band = True
                    elif val < 0.30:
                        in_band = False
        digit.underlines = min(max(layers, profile_layers), 4)


def _assign_dashes(system: _System) -> None:
    """Attach each dash to the closest note to its left in the same bar."""
    spans = system.spans
    if not spans:
        return
    for span in spans:
        in_span = [
            digit
            for digit in system.digits
            if span.x0 - 1 < digit.cx < span.x1
        ]
        if not in_span:
            continue
        for line in system.lines:
            if not (span.x0 - 1 < line.cx < span.x1):
                continue
            best: _Glyph | None = None
            for digit in in_span:
                if not (digit.y + digit.h * 0.15 <= line.cy <= digit.y + digit.h * 0.95):
                    continue
                if line.x < digit.right - 2:
                    continue
                if best is None or digit.right > best.right:
                    best = digit
            if best is not None:
                best.dashes += 1


def _duration(digit: _Glyph, bar_beats: float) -> float:
    base = 1.0 / (2 ** min(digit.underlines, 4))
    value = base * (1.5 if digit.dotted else 1.0)
    value += digit.dashes * base
    if value > bar_beats * 2:
        value = bar_beats * 2
    return value


def _midi_for(label: str, octave: int, tonic_pc: int, base_octave: int) -> int:
    degree = int(label)
    if not 1 <= degree <= 7:
        raise JianpuRecognitionError(f"invalid jianpu degree {label!r}")
    return (
        12 * (base_octave + 1)
        + tonic_pc
        + MAJOR_STEPS[degree - 1]
        + 12 * octave
    )


def _has_tie_arc(
    image: np.ndarray,
    *,
    barline_x: float,
    digit_top: float,
    bar_height: float,
) -> bool:
    """Return True when a thin slur arc crosses *barline_x* above the digits.

    A jianpu tie is printed as a small arc over the two notes, not as a
    separate glyph.  Restrict the search to the narrow band immediately above
    the digits so chord symbols and lyric text do not interfere.
    """
    import cv2

    if image.ndim == 3:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    else:
        gray = image
    height, width = gray.shape[:2]
    half_width = max(10, round(bar_height * 0.9))
    x0 = max(0, round(barline_x) - half_width)
    x1 = min(width, round(barline_x) + half_width)
    y0 = max(0, round(digit_top - bar_height * 0.90))
    y1 = min(height, round(digit_top - bar_height * 0.05))
    if x1 - x0 < 8 or y1 - y0 < 3:
        return False

    crop = gray[y0:y1, x0:x1]
    _threshold, mask = cv2.threshold(
        crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        mask, 8
    )
    min_width = max(8, round(bar_height * 0.25))
    max_height = max(10, round(bar_height * 0.40))
    for index in range(1, count):
        x, _y, component_width, component_height, area = stats[index]
        if component_width < min_width or not 2 <= component_height <= max_height:
            continue
        max_fill = 0.82 if component_height <= 3 else 0.58
        if area < 12 or area / float(component_width * component_height) > max_fill:
            continue
        left = x0 + x
        right = left + component_width
        if left < barline_x < right:
            return True
    return False


def _merge_tied_notes(
    notes: Sequence[MusicNote],
    *,
    bar_beats: float,
    arc_tie_starts: Sequence[float] = (),
) -> tuple[tuple[MusicNote, ...], int]:
    """Join same-pitch notes that are tied across a bar line.

    Jianpu prints a tie across a bar line as a slur.  The layout parser works
    one bar at a time and therefore cannot see that slur.  Two cases are
    handled:

    * a note that fills a whole bar and is followed by the same pitch at the
      next bar line (the common case in this repertoire);
    * any shorter note whose tie arc was detected in the source image
      (``arc_tie_starts`` holds the start beats of those notes).

    Repeated short notes and long-to-short repeats inside a bar stay
    untouched.
    """
    ordered = sorted(notes, key=lambda note: (note.start_beat, note.pitch))
    merged: list[MusicNote] = []
    joined = 0
    epsilon = 1e-6
    arc_starts = set(arc_tie_starts)
    prev_raw_start: float | None = None
    for note in ordered:
        if merged:
            previous = merged[-1]
            cross_bar_whole = (
                previous.duration >= bar_beats - epsilon
                and abs(note.start_beat % bar_beats) < epsilon
            )
            tied = cross_bar_whole or (prev_raw_start in arc_starts)
            if (
                tied
                and previous.pitch == note.pitch
                and abs(previous.end_beat - note.start_beat) < epsilon
            ):
                merged[-1] = replace(
                    previous, duration=note.end_beat - previous.start_beat
                )
                joined += 1
                prev_raw_start = note.start_beat
                continue
        merged.append(note)
        prev_raw_start = note.start_beat
    return tuple(merged), joined


# ---------------------------------------------------------------------------
# Printed chord symbols above the notation


@dataclass(frozen=True)
class PrintedChord:
    """One chord label read from the printed chord row."""

    bar_number: int
    start_beat: float
    duration: float
    symbol: str
    root_pc: int
    quality: str
    bass_pc: int | None
    inversion: int
    confidence: float | None
    raw_text: str
    x: float = 0.0


_CHORD_TOKEN_RE = re.compile(
    r"([A-Ga-g])([#b]?)(maj7|m7b5|m7|sus2|sus4|dim|aug|m|7|)"
    r"(?:/([A-Ga-g])([#b]?))?"
)

_NON_CHORD_TEXT_RE = re.compile(
    r"【[^】]*】|\b(?:Verse|Chorus|Bridge|Intro|Outro|Pre-?Chorus|To\s*Chorus|To\s*Coda|al\s*Coda|Coda|Fine|D\.?\s*C\.?|D\.?\s*S\.?)\b",
    re.IGNORECASE,
)


def _chord_plausibility(
    symbol: str, *, tonic_pc: int, key_pcs: set[int]
) -> float:
    """Small key-aware bonus used to pick between OCR readings of one label."""
    try:
        spec, _bass, _inv = parse_chord_symbol(symbol)
    except ValueError:
        return -0.20
    if spec.root_pc not in key_pcs:
        return -0.10
    relative = (spec.root_pc - tonic_pc) % 12
    quality = spec.quality
    if relative in (0, 5, 7):  # I, IV, V
        return 0.08 if quality in ("maj", "") else -0.05
    if relative in (2, 4, 9):  # ii, iii, vi
        return 0.08 if quality in ("m", "min") else -0.05
    if relative == 11:  # vii
        return 0.08 if quality == "dim" else -0.05
    return 0.02


def _normalize_chord_text(text: str) -> str:
    """Normalise common OCR errors in a chord label, stripping structural tags."""
    cleaned = _NON_CHORD_TEXT_RE.sub(" ", text)
    if not cleaned.strip():
        return ""
    value = cleaned.strip().replace("♯", "#").replace("♭", "b").replace("＃", "#")
    value = value.replace("Ｌ", "/").replace("L", "/")
    value = re.sub(r"\s+", "", value)
    # A trailing letter after a slash bass is usually a misread sharp (E/GA).
    value = re.sub(r"/([A-G])[AaIi]$", r"/\1#", value)
    # OCR often reads a superscript sharp as h/f/d/t/4/* (Cfm, Ctm, F4m).
    value = re.sub(r"([A-G])[hHfFdDtT4*](?=$|[m/0-9])", r"\1#", value)
    value = re.sub(r"[^A-Za-z0-9#/]", "", value)
    if value and value[0].islower():
        value = value[0].upper() + value[1:]
    return value


def _chord_tokens(text: str) -> list[str]:
    """Split OCR text into chord tokens (handles merged labels like CmF#m)."""
    value = _normalize_chord_text(text)
    if not value:
        return []
    return [match.group(0) for match in _CHORD_TOKEN_RE.finditer(value)]


def _fix_chord_key(token: str, key_pcs: set[int]) -> str:
    """Add an omitted sharp when the natural root is outside the song key."""
    match = _CHORD_TOKEN_RE.fullmatch(token)
    if not match:
        return token
    letter, accidental, suffix, bass_letter, bass_accidental = match.groups()

    def _root(name: str, acc: str) -> tuple[str, str]:
        if acc:
            return name, acc
        pc = pitch_class(name)
        sharp = (pc + 1) % 12
        if pc not in key_pcs and sharp in key_pcs:
            return name, "#"
        return name, acc

    letter, accidental = _root(letter.upper(), accidental or "")
    bass = ""
    if bass_letter:
        bass_letter, bass_accidental = _root(
            bass_letter.upper(), bass_accidental or ""
        )
        bass = f"/{bass_letter}{bass_accidental}"
    return f"{letter}{accidental}{suffix}{bass}"


def _bar_for_x(spans: Sequence[_BarSpan], x: float) -> _BarSpan:
    """Bar containing x; a label on a barline belongs to the next bar."""
    for span in spans[:-1]:
        if x < span.x0 + (span.x1 - span.x0) * 0.94:
            return span
    return spans[-1]


def extract_printed_chords(
    layout: JianpuLayout,
    *,
    key: str,
    bar_beats: float,
    reader: Any,
    bar_note_positions: dict[int, list[tuple[float, float]]] | None = None,
    bar_durations: dict[int, float] | None = None,
    bar_starts: dict[int, float] | None = None,
) -> tuple[list[PrintedChord], list[str]]:
    """Read chord symbols above every system and map them to bars and note beats."""
    if not hasattr(reader, "read_line_boxes"):
        return [], []
    import cv2

    tonic_pc, _mode = parse_key_name(key)
    key_pcs = {(tonic_pc + step) % 12 for step in MAJOR_STEPS}
    warnings: list[str] = []
    raw: list[tuple[int, float, str, float, bool, str]] = []
    bar_spans: dict[int, tuple[float, float, float, float]] = {}
    system_first_bars: set[int] = set()
    bar_offset = 0
    for system in layout.systems:
        spans = system.spans
        if not spans or not system.digits:
            bar_offset += len(spans)
            continue
        digit_top = min(digit.y for digit in system.digits)
        bar_h = system.bar_height
        y0 = max(0, int(digit_top - 1.55 * bar_h))
        y1 = min(layout.image.shape[0], int(digit_top - 0.18 * bar_h))
        if y1 <= y0:
            bar_offset += len(spans)
            continue
        for span in spans:
            bar_spans[bar_offset + span.bar_number] = (span.x0, span.x1, y0, y1)
        system_first_bars.add(bar_offset + spans[0].bar_number)

        for scale, top, bottom in (
            (1, 1.55, 0.18),
            (2, 1.55, 0.18),
            (1, 2.20, 0.10),
        ):
            pass_y0 = max(0, int(digit_top - top * bar_h))
            pass_y1 = min(
                layout.image.shape[0], int(digit_top - bottom * bar_h)
            )
            crop = layout.image[pass_y0:pass_y1]
            if scale == 2:
                crop = cv2.resize(
                    crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC
                )
            try:
                items = reader.read_line_boxes(crop)
            except Exception as exc:  # noqa: BLE001 - OCR failure must not lose notes
                warnings.append(
                    f"printed chord OCR failed for system at "
                    f"y={system.cy:.0f}: {exc}"
                )
                break
            for text, confidence, box in items:
                x0, _box_y0, x1, _box_y1 = box
                tokens = _chord_tokens(text)
                if not tokens:
                    continue
                merged = len(tokens) > 1
                for index, token in enumerate(tokens):
                    fixed = _fix_chord_key(token, key_pcs)
                    try:
                        spec, bass_pc, inversion = parse_chord_symbol(fixed)
                    except ValueError:
                        continue
                    x = (x0 + (index + 0.5) * (x1 - x0) / len(tokens)) / scale
                    span = _bar_for_x(spans, x)
                    bar = bar_offset + span.bar_number
                    raw.append(
                        (bar, x, spec.symbol, float(confidence), merged, fixed)
                    )
        bar_offset += len(spans)

    # Collapse the 1x/2x passes (and the two halves of a merged label) by x.
    groups: list[dict[str, Any]] = []
    for bar, x, symbol, confidence, merged, raw_text in sorted(
        raw, key=lambda item: (item[0], item[1])
    ):
        for group in groups:
            if group["bar"] == bar and abs(group["x"] - x) <= 9.0:
                group["members"].append(
                    (x, symbol, confidence, merged, raw_text)
                )
                group["x"] = (group["x"] + x) / 2
                break
        else:
            groups.append(
                {
                    "bar": bar,
                    "x": x,
                    "members": [(x, symbol, confidence, merged, raw_text)],
                }
            )

    by_bar: dict[int, list[tuple[float, str, float, str]]] = {}
    for group in groups:
        def _rank(member: tuple[float, str, float, bool, str]) -> float:
            _x, symbol, confidence, _merged, _raw = member
            return confidence + _chord_plausibility(
                symbol, tonic_pc=tonic_pc, key_pcs=key_pcs
            )

        x, symbol, confidence, _merged, raw_text = max(
            group["members"], key=_rank
        )
        by_bar.setdefault(group["bar"], []).append(
            (x, symbol, confidence, raw_text)
        )

    for bar in sorted(system_first_bars):
        if by_bar.get(bar) or not by_bar.get(bar + 1):
            continue
        _x, symbol, _conf, raw_text = by_bar[bar + 1][0]
        x0, _x1, _y0, _y1 = bar_spans[bar]
        by_bar[bar] = [(x0 + 12.0, symbol, 0.50, raw_text)]
        warnings.append(
            f"bar {bar}: printed chord missing; copied {symbol} from the next bar"
        )

    for bar in range(1, max(bar_spans, default=0) + 1):
        if by_bar.get(bar):
            continue
        bounds = bar_spans.get(bar)
        if bounds is None:
            continue
        x0, x1, y0, y1 = bounds
        crop = layout.image[y0:y1, max(0, int(x0) + 2) : int(x1) - 2]
        if crop.size == 0 or not hasattr(reader, "read_text"):
            continue
        try:
            text, confidence = reader.read_text(crop)
        except Exception:  # noqa: BLE001
            continue
        tokens = _chord_tokens(text)
        if len(tokens) != 1 or confidence < 0.45:
            continue
        fixed = _fix_chord_key(tokens[0], key_pcs)
        try:
            spec, _bass_pc, _inversion = parse_chord_symbol(fixed)
        except ValueError:
            continue
        by_bar[bar] = [(x0 + (x1 - x0) / 2, spec.symbol, confidence, fixed)]
        warnings.append(
            f"bar {bar}: recovered printed chord {spec.symbol} with per-bar OCR"
        )

    chords: list[PrintedChord] = []
    for bar in sorted(by_bar):
        deduped: list[tuple[float, str, float, str]] = []
        seen: set[str] = set()
        for item in sorted(by_bar[bar], key=lambda entry: entry[0]):
            if item[1] in seen:
                continue
            seen.add(item[1])
            deduped.append(item)
        items = deduped[:6]
        count = len(items)
        bar_dur = bar_durations.get(bar, bar_beats) if bar_durations else bar_beats
        bar_start = bar_starts.get(bar, (bar - 1) * bar_beats) if bar_starts else (bar - 1) * bar_beats
        note_pts = bar_note_positions.get(bar, []) if bar_note_positions else []

        # Align multi-chord starts to the closest note beat in this bar when available
        starts_in_bar: list[float] = []
        for idx_c, (cx_chord, _sym, _conf, _raw) in enumerate(items):
            if idx_c == 0 or count == 1:
                starts_in_bar.append(0.0)
                continue
            if note_pts:
                closest_cx, closest_beat = min(note_pts, key=lambda pt: abs(pt[0] - cx_chord))
                snapped = round(max(0.0, closest_beat - bar_start) * 2.0) / 2.0
            else:
                snapped = round((idx_c * (bar_dur / count)) * 2.0) / 2.0
            min_allowed = starts_in_bar[-1] + 0.5
            max_allowed = max(min_allowed, bar_dur - 0.5 * (count - idx_c))
            snapped = max(min_allowed, min(max_allowed, snapped))
            starts_in_bar.append(snapped)

        for index, (cx_chord, symbol, confidence, raw_text) in enumerate(items):
            local_start = starts_in_bar[index]
            local_end = starts_in_bar[index + 1] if index + 1 < count else bar_dur
            dur = max(0.25, local_end - local_start)
            spec, bass_pc, inversion = parse_chord_symbol(symbol)
            chords.append(
                PrintedChord(
                    bar_number=bar,
                    start_beat=bar_start + local_start,
                    duration=dur,
                    symbol=spec.symbol,
                    root_pc=spec.root_pc,
                    quality=spec.quality,
                    bass_pc=bass_pc,
                    inversion=inversion,
                    confidence=confidence,
                    raw_text=raw_text,
                    x=cx_chord,
                )
            )
            if confidence < 0.60:
                warnings.append(
                    f"bar {bar}: low-confidence printed chord {symbol} "
                    f"({confidence:.2f})"
                )
    return chords, warnings


def _apply_printed_chords(
    score: SongScore,
    printed: Sequence[PrintedChord],
) -> tuple[SongScore, list[str], list[dict[str, Any]]]:
    """Build a complete chord grid: printed labels, inferred where missing."""
    from backend.music.chord_analysis import analyze_chords

    inferred = analyze_chords(score)
    total_bars = len(score.measures)
    warnings: list[str] = []
    grid: list[dict[str, Any]] = []
    events: list[ChordEvent] = []

    def _inferred_at(beat: float) -> ChordEvent:
        for event in inferred.events:
            if event.start_beat - 1e-6 <= beat < event.end_beat - 1e-6:
                return event
        return inferred.events[-1]

    by_bar: dict[int, list[PrintedChord]] = {}
    for chord in printed:
        if 1 <= chord.bar_number <= total_bars:
            by_bar.setdefault(chord.bar_number, []).append(chord)

    for bar in range(1, total_bars + 1):
        measure = score.measures[bar - 1]
        start = measure.start_beat
        bar_dur = measure.duration
        items = sorted(by_bar.get(bar, []), key=lambda item: item.start_beat)
        bar_events: list[ChordEvent] = []
        if items:
            cursor = start
            for index, item in enumerate(items):
                if index + 1 < len(items):
                    next_start = max(cursor + 0.25, min(start + bar_dur - 0.25, items[index + 1].start_beat))
                else:
                    next_start = start + bar_dur
                bar_events.append(
                    ChordEvent(
                        root_pc=item.root_pc,
                        quality=item.quality,
                        start_beat=cursor,
                        duration=max(0.25, next_start - cursor),
                        bass_pc=item.bass_pc,
                        inversion=item.inversion,
                        symbol=item.symbol,
                        confidence=item.confidence,
                        source=ChordSource.PRINTED,
                    )
                )
                cursor = next_start
        else:
            fallback = _inferred_at(start)
            bar_events.append(
                ChordEvent(
                    root_pc=fallback.root_pc,
                    quality=fallback.quality,
                    start_beat=start,
                    duration=bar_dur,
                    bass_pc=fallback.bass_pc,
                    inversion=fallback.inversion,
                    symbol=fallback.symbol,
                    candidates=fallback.candidates,
                    confidence=fallback.confidence,
                    source=ChordSource.INFERRED,
                )
            )
            warnings.append(
                f"bar {bar}: printed chord missing; using inferred {fallback.symbol}"
            )
        events.extend(bar_events)
        for event in bar_events:
            grid.append(
                {
                    "bar": bar,
                    "start_beat": event.start_beat,
                    "duration": event.duration,
                    "symbol": event.symbol,
                    "root_pc": event.root_pc,
                    "quality": event.quality,
                    "bass_pc": event.bass_pc,
                    "inversion": event.inversion,
                    "source": event.source.value,
                    "confidence": event.confidence,
                }
            )

    metadata = {
        **score.metadata,
        "chord_grid": grid,
        "chord_warnings": warnings,
        "printed_chord_count": sum(1 for event in events if event.source is ChordSource.PRINTED),
    }
    updated = replace(score, chords=tuple(event.to_chord() for event in events), metadata=metadata)
    updated.validate()
    return updated, warnings, grid


@dataclass
class JianpuParseResult:
    score: SongScore
    warnings: list[str]
    metadata: dict[str, Any]


class JianpuParser:
    """Convert a :class:`JianpuLayout` to a :class:`SongScore`."""

    def __init__(
        self,
        *,
        key: str = "C major",
        tempo: float = DEFAULT_TEMPO,
        time_signature: TimeSignature = DEFAULT_TIME_SIGNATURE,
        base_octave: int = DEFAULT_BASE_OCTAVE,
        title: str = "",
    ) -> None:
        self.key = key
        self.tempo = float(tempo)
        self.time_signature = time_signature
        self.base_octave = int(base_octave)
        self.title = title

    def parse(self, layout: JianpuLayout) -> JianpuParseResult:
        tonic_pc, mode = parse_key_name(self.key)
        if mode != "major":
            raise JianpuRecognitionError(
                "first-phase jianpu recognition supports major keys only; "
                f"got {self.key!r}"
            )
        bar_beats = self.time_signature.bar_beats
        warnings = list(layout.warnings)
        measures: list[Measure] = []
        all_notes: list[MusicNote] = []
        rests: list[Rest] = []
        bar_number = 0
        start_beat = 0.0
        arc_tie_starts: list[float] = []
        pickup_bars: list[dict[str, Any]] = []
        bar_note_positions: dict[int, list[tuple[float, float]]] = {}
        bar_durations: dict[int, float] = {}
        bar_starts: dict[int, float] = {}
        system_note_positions: list[list[tuple[float, float, float, str]]] = []
        previous_last: MusicNote | None = None
        previous_barline_x: float | None = None
        previous_digit_top: float | None = None
        previous_bar_height: float | None = None

        for system in layout.systems:
            _assign_dashes(system)
            spans = system.spans
            sys_notes: list[tuple[float, float, float, str]] = []
            if not spans:
                warnings.append(
                    f"system at y={system.cy:.0f}: no complete bar found"
                )
                system_note_positions.append(sys_notes)
                continue
            for span in spans:
                bar_number += 1
                digits = [
                    digit
                    for digit in system.digits
                    if span.x0 - 1 < digit.cx < span.x1
                ]
                if not digits:
                    warnings.append(
                        f"bar {bar_number}: no note glyphs; inserting a rest"
                    )
                    rest = Rest(
                        start_beat=start_beat,
                        duration=bar_beats,
                        part_id="P1",
                        staff_id=1,
                        voice_id=1,
                    )
                    rests.append(rest)
                    measures.append(
                        Measure(
                            measure_number=bar_number,
                            start_beat=start_beat,
                            duration=bar_beats,
                        )
                    )
                    previous_last = None
                    previous_barline_x = None
                    previous_digit_top = None
                    previous_bar_height = None
                    start_beat += bar_beats
                    continue

                events: list[tuple[_Glyph, float]] = []
                for digit in sorted(digits, key=lambda item: item.cx):
                    if digit.label not in {"0", "1", "2", "3", "4", "5", "6", "7"}:
                        warnings.append(
                            f"bar {bar_number}: unread digit {digit.label!r} at "
                            f"x={digit.cx:.0f}; skipped"
                        )
                        continue
                    duration = _duration(digit, bar_beats)
                    events.append((digit, duration))

                total = sum(duration for _digit, duration in events)
                if total <= 0:
                    warnings.append(
                        f"bar {bar_number}: no usable duration; inserting a rest"
                    )
                    rests.append(
                        Rest(
                            start_beat=start_beat,
                            duration=bar_beats,
                            part_id="P1",
                            staff_id=1,
                            voice_id=1,
                        )
                    )
                    measures.append(
                        Measure(
                            measure_number=bar_number,
                            start_beat=start_beat,
                            duration=bar_beats,
                        )
                    )
                    previous_last = None
                    previous_barline_x = None
                    previous_digit_top = None
                    previous_bar_height = None
                    start_beat += bar_beats
                    continue

                # Preserve genuine incomplete/pickup bars instead of stretching them to full bar_beats
                # (bar 1 or multi-event pickup bars; bare single-note final bars stay padded)
                is_final_bar = (
                    system is layout.systems[-1] and span is spans[-1]
                )
                is_clean_pickup = (
                    not is_final_bar
                    and (bar_number == 1 or len(events) >= 2)
                    and 0.25 <= total <= bar_beats - 0.5 + 1e-6
                    and abs(total * 2.0 - round(total * 2.0)) <= 1e-4
                )
                actual_bar_dur = float(total) if is_clean_pickup else bar_beats
                if is_clean_pickup:
                    pickup_bars.append({"bar": bar_number, "beats": round(actual_bar_dur, 4)})
                    warnings.append(
                        f"bar {bar_number}: incomplete/pickup bar ({actual_bar_dur:g} beats)"
                    )
                elif abs(total - bar_beats) > 0.01:
                    if total < bar_beats:
                        warnings.append(
                            f"bar {bar_number}: durations sum to {total:g} beats; "
                            f"extending the last event to {bar_beats:g}"
                        )
                    else:
                        warnings.append(
                            f"bar {bar_number}: durations sum to {total:g} beats; "
                            f"clipping to {bar_beats:g}"
                        )

                cursor = start_beat
                note_events: list[MusicNote] = []
                note_glyphs: list[_Glyph] = []
                rest_events: list[Rest] = []
                note_pts: list[tuple[float, float]] = []
                for index, (digit, duration) in enumerate(events):
                    if not is_clean_pickup and total < bar_beats and index == len(events) - 1:
                        duration += bar_beats - total
                    remaining = start_beat + actual_bar_dur - cursor
                    duration = min(duration, remaining)
                    if duration <= 1e-6:
                        continue
                    note_pts.append((digit.cx, cursor))
                    if digit.label == "0":
                        rest_events.append(
                            Rest(
                                start_beat=cursor,
                                duration=duration,
                                part_id="P1",
                                staff_id=1,
                                voice_id=1,
                            )
                        )
                        sys_notes.append((digit.cx, cursor, cursor + duration, f"r{bar_number}_{index}"))
                    else:
                        octave = digit.high_dots - digit.low_dots
                        midi = _midi_for(
                            digit.label, octave, tonic_pc, self.base_octave
                        )
                        if not 0 <= midi <= 127:
                            warnings.append(
                                f"bar {bar_number}: pitch {midi} out of MIDI range; "
                                "clamping"
                            )
                            midi = max(0, min(127, midi))
                        note_events.append(
                            MusicNote(
                                pitch=midi,
                                start_beat=cursor,
                                duration=duration,
                                velocity=80,
                                voice=VOICE_RIGHT,
                                part_id="P1",
                                staff_id=1,
                                voice_id=1,
                            )
                        )
                        note_glyphs.append(digit)
                        sys_notes.append((digit.cx, cursor, cursor + duration, f"n{bar_number}_{index}"))
                    cursor += duration

                for n_idx in range(len(note_events) - 1):
                    n_prev, n_cur = note_events[n_idx], note_events[n_idx + 1]
                    d_prev, d_cur = note_glyphs[n_idx], note_glyphs[n_idx + 1]
                    if (
                        n_prev.pitch == n_cur.pitch
                        and abs(n_prev.end_beat - n_cur.start_beat) < 1e-6
                        and _has_tie_arc(
                            layout.image,
                            barline_x=(d_prev.cx + d_cur.cx) / 2.0,
                            digit_top=min(d_prev.y, d_cur.y),
                            bar_height=system.bar_height,
                        )
                    ):
                        arc_tie_starts.append(n_prev.start_beat)

                measure = Measure(
                    measure_number=bar_number,
                    start_beat=start_beat,
                    duration=actual_bar_dur,
                    notes=tuple(note_events),
                )
                measures.append(measure)
                bar_starts[bar_number] = start_beat
                bar_durations[bar_number] = actual_bar_dur
                bar_note_positions[bar_number] = note_pts
                all_notes.extend(note_events)
                rests.extend(rest_events)
                if (
                    previous_last is not None
                    and note_events
                    and previous_barline_x is not None
                    and previous_digit_top is not None
                    and previous_bar_height is not None
                    and note_events[0].pitch == previous_last.pitch
                    and abs(previous_last.end_beat - note_events[0].start_beat) < 1e-6
                    and abs(note_events[0].start_beat - start_beat) < 1e-6
                    and _has_tie_arc(
                        layout.image,
                        barline_x=previous_barline_x,
                        digit_top=previous_digit_top,
                        bar_height=previous_bar_height,
                    )
                ):
                    arc_tie_starts.append(previous_last.start_beat)
                if note_events:
                    previous_last = note_events[-1]
                    previous_barline_x = span.x1
                    previous_digit_top = min(digit.y for digit in digits)
                    previous_bar_height = system.bar_height
                else:
                    previous_last = None
                    previous_barline_x = None
                    previous_digit_top = None
                    previous_bar_height = None
                start_beat += actual_bar_dur
            system_note_positions.append(sys_notes)

        if not measures:
            raise JianpuRecognitionError("no bars could be parsed from the image")

        all_notes, tied_notes = _merge_tied_notes(
            all_notes, bar_beats=bar_beats, arc_tie_starts=arc_tie_starts
        )
        if tied_notes:
            warnings.append(
                f"merged {tied_notes} tied note(s) across barlines"
            )

        score = SongScore(
            song_id=_song_id(layout.image, title=self.title),
            title=self.title or "Jianpu transcription",
            key=self.key,
            tempo=self.tempo,
            time_signature=self.time_signature,
            tempo_map=(TempoMark(0.0, self.tempo),),
            measures=tuple(measures),
            sections=(Section("melody", 1, len(measures)),),
            chords=(),
            tracks=(),
            arrangement=ArrangementConfig(
                pattern="none", body_bars=len(measures), intro_bars=0, outro_bars=0
            ),
            metadata={
                "source_type": "jianpu",
                "engine": JIANPU_ENGINE,
                "base_octave": self.base_octave,
                "systems": len(layout.systems),
                "tied_notes": tied_notes,
                "pickup_bars": pickup_bars,
            },
            notes=tuple(all_notes),
            rests=tuple(rests),
            parts=(Part("P1", "Melody", (1,)),),
            key_signature_events=(
                KeySignatureEvent(
                    beat=0.0,
                    tonic=tonic_pc,
                    mode=mode,
                    fifths=key_fifths(tonic_pc, mode),
                ),
            ),
            time_signature_events=(
                TimeSignatureEvent(0.0, self.time_signature),
            ),
            key_signature=self.key,
            tonal_center=self.key,
        )
        score = replace(score, measures=with_measure_notes(score.measures, score.notes))
        score.validate()
        metadata = {
            "systems": len(layout.systems),
            "measures": len(measures),
            "notes": len(all_notes),
            "tied_notes": tied_notes,
            "rests": len(rests),
            "base_octave": self.base_octave,
            "digits": sum(len(system.digits) for system in layout.systems),
            "pickup_bars": pickup_bars,
            "_bar_note_positions": bar_note_positions,
            "_bar_durations": bar_durations,
            "_bar_starts": bar_starts,
            "_system_note_positions": system_note_positions,
        }
        return JianpuParseResult(score=score, warnings=warnings, metadata=metadata)


def _song_id(image: np.ndarray, *, title: str) -> str:
    digest = hashlib.sha1()
    digest.update(np.ascontiguousarray(image).tobytes())
    digest.update(title.encode("utf-8"))
    return f"jianpu-{digest.hexdigest()[:10]}"


# ---------------------------------------------------------------------------
# Header parsing


@dataclass
class JianpuHeader:
    key: str = "C major"
    time_signature: TimeSignature = DEFAULT_TIME_SIGNATURE
    tempo: float = DEFAULT_TEMPO
    title: str = ""
    warnings: list[str] = field(default_factory=list)


def _parse_header_text(text: str, *, fallback_title: str = "") -> JianpuHeader:
    header = JianpuHeader(title=fallback_title)
    key_match = re.search(r"1\s*[=＝]\s*([A-Ga-g])\s*([#♯b♭]?)", text)
    if not key_match:
        key_match = re.search(r"([A-Ga-g])\s*([#♯b♭]?)\s*调", text)
    if key_match:
        letter, accidental = key_match.groups()
        accidental = {"♯": "#", "♭": "b"}.get(accidental, accidental)
        header.key = f"{letter.upper()}{accidental} major"
    else:
        header.warnings.append("key signature not found; assuming 1=C")
    time_match = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if time_match:
        numerator, denominator = (int(value) for value in time_match.groups())
        try:
            header.time_signature = TimeSignature(numerator, denominator)
        except ValueError:
            header.warnings.append(
                f"invalid time signature {numerator}/{denominator}; assuming 4/4"
            )
    else:
        header.warnings.append("time signature not found; assuming 4/4")
    tempo_match = re.search(r"(?:♩|J|q|Q)\s*[=＝]\s*(\d{2,3})", text)
    if tempo_match:
        header.tempo = float(tempo_match.group(1))
    else:
        # OCR often drops the quarter-note glyph `♩`, leaving `= 66`
        bare_tempo = re.search(r"(?:^|\s)[=＝]\s*(\d{2,3})(?:\s|$)", text)
        if bare_tempo and 40 <= int(bare_tempo.group(1)) <= 220:
            header.tempo = float(bare_tempo.group(1))
        else:
            header.warnings.append("tempo not found; assuming 80 BPM")
    if not header.title:
        candidates = [
            line.strip()
            for line in text.splitlines()
            if len(line.strip()) >= 2
            and re.search(r"[\u4e00-\u9fff]", line)
            and not re.search(r"[=＝/\d]", line)
        ]
        if candidates:
            header.title = candidates[0]
    return header


def _header_text(
    image_bgr: np.ndarray,
    *,
    reader: RapidOCRDigitReader,
    first_cy: float,
    bar_height: float,
) -> str:
    height = image_bgr.shape[0]
    bottom = int(max(0, min(height, first_cy - 5)))
    top = int(max(0, first_cy - 8.0 * bar_height))
    crop = image_bgr[top:bottom]
    if crop.size == 0:
        return ""
    try:
        lines = reader.read_lines(crop)
    except Exception as exc:  # noqa: BLE001  # pragma: no cover - OCR failure fallback
        logger.warning("header OCR failed: %s", exc)
        return ""
    return "\n".join(text for text, _score in lines)


# ---------------------------------------------------------------------------
# Structure & lyric alignment


_SECTION_TAG_RE = re.compile(
    r"【?\b(Verse|Chorus|Bridge|Intro|Outro|Pre-?Chorus|前奏|主歌|副歌|桥段|间奏\d*|尾奏)\b[^】\n]*】?",
    re.IGNORECASE,
)
_NAV_TAG_RE = re.compile(
    r"(D\.?\s*C\.?\s*(?:al\s*Coda)?|D\.?\s*S\.?\s*(?:al\s*Coda)?|To\s*Chorus|To\s*Coda)",
    re.IGNORECASE,
)


def extract_structure_markers(
    layout: JianpuLayout,
    *,
    reader: DigitReader,
    score: SongScore,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Detect 【Verse】/【Chorus】/【Bridge】/【间奏】 and D.C./To Chorus markers."""
    read_line_boxes = getattr(reader, "read_line_boxes", None)
    if read_line_boxes is None:
        return [], [], []

    from backend.music.phrase_analysis import analyze_bar_pickup

    image = layout.image
    height = image.shape[0]
    total_bars = len(score.measures)
    section_hits: list[tuple[int, str]] = []
    markers: list[dict[str, Any]] = []
    warnings: list[str] = []
    bar_offset = 0

    for system in sorted(layout.systems, key=lambda item: item.cy):
        spans = system.spans
        if not spans:
            continue
        top = max(0, round(system.cy - 1.50 * system.bar_height))
        bottom = min(height, round(system.cy + 1.45 * system.bar_height))
        if bottom - top < 8:
            bar_offset += len(spans)
            continue
        crop = image[top:bottom, :]
        try:
            lines = read_line_boxes(crop)
        except Exception:  # noqa: BLE001
            bar_offset += len(spans)
            continue
        for text, conf, box in lines:
            if float(conf) < 0.35:
                continue
            cx = (float(box[0]) + float(box[2])) / 2.0
            span = _bar_for_x(spans, cx)
            bar = min(total_bars, max(1, bar_offset + span.bar_number))

            sec_m = _SECTION_TAG_RE.search(text)
            if sec_m:
                raw_name = sec_m.group(0).strip("【】 ")
                if not any(b == bar and n == raw_name for b, n in section_hits):
                    section_hits.append((bar, raw_name))
                    markers.append({"bar": bar, "kind": "section", "label": raw_name})

            nav_m = _NAV_TAG_RE.search(text)
            if nav_m:
                nav_label = " ".join(nav_m.group(0).split())
                markers.append({"bar": bar, "kind": "navigation", "label": nav_label})
                warnings.append(f"bar {bar}: detected navigation marker {nav_label!r}")
        bar_offset += len(spans)

    section_hits.sort(key=lambda item: item[0])
    # Deduplicate same bar keeping first label
    deduped_hits: list[tuple[int, str]] = []
    seen_bars: set[int] = set()
    for bar, name in section_hits:
        if bar not in seen_bars:
            seen_bars.add(bar)
            deduped_hits.append((bar, name))

    auto_segments: list[dict[str, Any]] = []
    for idx, (s_bar, s_name) in enumerate(deduped_hits):
        e_bar = (deduped_hits[idx + 1][0] - 1) if idx + 1 < len(deduped_hits) else total_bars
        e_bar = max(s_bar, min(total_bars, e_bar))
        _pk, offset_beats = analyze_bar_pickup(score, s_bar)
        auto_segments.append(
            {
                "name": s_name[:40],
                "start_bar": s_bar,
                "end_bar": e_bar,
                "start_offset_beats": offset_beats,
                "transition_bars": 0,
            }
        )
    return auto_segments, markers, warnings


_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_LYRIC_TOKEN_RE = re.compile(r"[\u3400-\u9fff][，,。.！!？?；;：:、]?")


def extract_lyrics(
    layout: JianpuLayout,
    *,
    reader: DigitReader,
) -> list[dict[str, object]]:
    """Read the printed lyric line under each system and map it to bars."""
    lyrics, _alignments = extract_lyrics_and_alignments(layout, reader=reader)
    return lyrics


def extract_lyrics_and_alignments(
    layout: JianpuLayout,
    *,
    reader: DigitReader,
    system_note_positions: Sequence[Sequence[tuple[float, float, float, str]]] = (),
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Read printed lyrics and align syllables to melody notes by x-coordinate."""
    read_line_boxes = getattr(reader, "read_line_boxes", None)
    if read_line_boxes is None:
        return [], []
    image = layout.image
    height, _width = image.shape[:2]
    lyrics: list[dict[str, object]] = []
    alignments: list[dict[str, object]] = []
    seen: set[tuple[int, int, str]] = set()
    bar_offset = 0
    systems = sorted(layout.systems, key=lambda item: item.cy)
    for index, system in enumerate(systems):
        spans = system.spans
        top = max(0, round(system.cy + 0.55 * system.bar_height))
        if index + 1 < len(systems):
            following = systems[index + 1]
            bottom = max(top + 4, round(following.cy - 0.90 * following.bar_height))
        else:
            bottom = min(height, round(system.cy + 2.65 * system.bar_height))
        if bottom - top < 6:
            bar_offset += len(spans)
            continue
        crop = image[top:bottom, :]
        try:
            lines = read_line_boxes(crop)
        except Exception:  # noqa: BLE001 - lyrics are optional
            bar_offset += len(spans)
            continue
        sys_notes = (
            system_note_positions[index]
            if index < len(system_note_positions)
            else ()
        )
        valid_boxes: list[tuple[float, int, str, float, float, float]] = []
        for text, score, box in lines:
            cleaned = " ".join(str(text).strip().split())
            if not cleaned or not _CJK_RE.search(cleaned):
                continue
            if float(score) < 0.35:
                continue
            lx0, ly0, lx1, ly1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
            center = (lx0 + lx1) / 2.0
            bar = None
            for span in spans:
                if span.x0 - 2.0 <= center < span.x1 + 2.0:
                    bar = bar_offset + span.bar_number
                    break
            if bar is None:
                continue
            y_center = (ly0 + ly1) / 2.0
            valid_boxes.append((y_center, bar, cleaned, float(score), lx0, lx1))

        row_tol = max(8.0, 0.35 * system.bar_height)
        verse_rows: list[list[tuple[float, int, str, float, float, float]]] = []
        for item in sorted(valid_boxes, key=lambda it: (it[0], it[1], it[4])):
            if not verse_rows or abs(item[0] - verse_rows[-1][0][0]) > row_tol:
                verse_rows.append([item])
            else:
                verse_rows[-1].append(item)

        for verse_idx, row_items in enumerate(verse_rows):
            for _y_c, bar, cleaned, score, lx0, lx1 in row_items:
                key = (bar, verse_idx, cleaned)
                if key in seen:
                    continue
                seen.add(key)
                lyrics.append(
                    {
                        "bar": bar,
                        "text": cleaned,
                        "confidence": round(score, 3),
                        "line": verse_idx,
                    }
                )
                if sys_notes:
                    syllables = _LYRIC_TOKEN_RE.findall(cleaned)
                    if syllables:
                        box_w = max(1.0, lx1 - lx0)
                        for s_idx, syl in enumerate(syllables):
                            char_cx = lx0 + (s_idx + 0.5) * box_w / len(syllables)
                            nearest_cx, n_start, n_end, n_id = min(
                                sys_notes, key=lambda item: abs(item[0] - char_cx)
                            )
                            if abs(nearest_cx - char_cx) <= max(40.0, system.bar_height * 2.5):
                                alignments.append(
                                    {
                                        "lyric_id": f"lyr-{index}-{len(alignments) + 1}",
                                        "syllable": syl,
                                        "start_beat": round(n_start, 4),
                                        "end_beat": round(n_end, 4),
                                        "note_ids": [n_id],
                                        "line": verse_idx,
                                        "confidence": round(score, 3),
                                    }
                                )
        bar_offset += len(spans)
    lyrics.sort(key=lambda item: (int(item["line"]), int(item["bar"]), str(item["text"])))
    alignments.sort(key=lambda item: (float(item["start_beat"]), float(item["end_beat"])))
    return lyrics, alignments


def recognize_jianpu(
    image: str | Path,
    *,
    work_dir: str | Path | None = None,
    reader: DigitReader | None = None,
    title: str | None = None,
    key: str | None = None,
    tempo: float | None = None,
    time_signature: TimeSignature | None = None,
    base_octave: int = DEFAULT_BASE_OCTAVE,
) -> Any:
    """Recognise a jianpu image and return a ``ScoreRecognitionResult``.

    ``work_dir`` is accepted for parity with the staff OMR adapter; the
    recogniser writes no intermediate files.
    """
    from backend.omr.recognition import (
        RecognitionStatus,
        ScoreRecognitionResult,
    )

    del work_dir  # reserved for parity with recognize_score
    path = Path(image)
    if not path.is_file():
        raise JianpuRecognitionError(f"image not found: {path}")
    import cv2

    image_bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image_bgr is None:
        raise JianpuRecognitionError(f"cannot read image: {path}")

    ocr = reader or RapidOCRDigitReader()
    layout = JianpuLayout.from_image(image_bgr, reader=ocr)
    header = _parse_header_text(
        _header_text_for(image_bgr, ocr, layout), fallback_title=""
    )
    if not header.title:
        header.title = path.stem
    if title:
        header.title = title
    if key:
        header.key = key
    if tempo is not None:
        header.tempo = float(tempo)
    if time_signature is not None:
        header.time_signature = time_signature

    parser = JianpuParser(
        key=header.key,
        tempo=header.tempo,
        time_signature=header.time_signature,
        base_octave=base_octave,
        title=header.title,
    )
    parsed = parser.parse(layout)
    warnings = list(header.warnings) + list(parsed.warnings)
    score = parsed.score
    bar_note_positions = parsed.metadata.pop("_bar_note_positions", {})
    bar_durations = parsed.metadata.pop("_bar_durations", {})
    bar_starts = parsed.metadata.pop("_bar_starts", {})
    system_note_positions = parsed.metadata.pop("_system_note_positions", ())
    try:
        printed, chord_warnings = extract_printed_chords(
            layout,
            key=header.key,
            bar_beats=header.time_signature.bar_beats,
            reader=ocr,
            bar_note_positions=bar_note_positions,
            bar_durations=bar_durations,
            bar_starts=bar_starts,
        )
        warnings.extend(chord_warnings)
        if printed:
            score, prefill_warnings, _grid = _apply_printed_chords(score, printed)
            warnings.extend(prefill_warnings)
            parsed.metadata["printed_chords"] = len(printed)
            parsed.metadata["chord_fallbacks"] = len(prefill_warnings)
            parsed.metadata["chord_source"] = "printed"
    except Exception as exc:  # noqa: BLE001 - accompaniment still works without chords
        warnings.append(f"printed chord extraction skipped: {exc}")

    lyrics: list[dict[str, object]] = []
    lyric_alignments: list[dict[str, object]] = []
    try:
        lyrics, lyric_alignments = extract_lyrics_and_alignments(
            layout, reader=ocr, system_note_positions=system_note_positions
        )
    except Exception as exc:  # noqa: BLE001 - lyrics are optional
        warnings.append(f"lyric extraction skipped: {exc}")
    if lyrics:
        parsed.metadata["lyrics"] = lyrics
        score.metadata["lyrics"] = lyrics
    if lyric_alignments:
        parsed.metadata["lyric_alignments"] = lyric_alignments
        score.metadata["lyric_alignments"] = lyric_alignments

    try:
        auto_segments, markers, struct_warnings = extract_structure_markers(
            layout, reader=ocr, score=score
        )
        warnings.extend(struct_warnings)
        if markers:
            parsed.metadata["structure_markers"] = markers
            score.metadata["structure_markers"] = markers
        if auto_segments:
            parsed.metadata["segments"] = auto_segments
            score.metadata["segments"] = auto_segments
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"structure extraction skipped: {exc}")

    statistics = {
        "parts": 1,
        "staves": ["P1:1"],
        "measures": len(score.measures),
        "notes": len(score.notes),
        "rests": len(score.rests),
        "chords": len(score.chords),
        "lyrics": len(lyrics),
        "lyric_alignments": len(lyric_alignments),
        "duration_beats": score.total_beats,
    }
    status = RecognitionStatus.OK if score.notes else RecognitionStatus.FAILED
    metadata = {
        **parsed.metadata,
        "header": {
            "key": header.key,
            "time_signature": str(header.time_signature),
            "tempo": header.tempo,
            "title": header.title,
        },
        "source_image": str(path),
    }
    return ScoreRecognitionResult(
        status=status,
        source_path=path,
        source_type="jianpu",
        engine=JIANPU_ENGINE,
        engine_version=JIANPU_ENGINE_VERSION,
        song_score=score,
        mxl_path=None,
        prepared_images=(),
        warnings=tuple(warnings),
        metadata=metadata,
        statistics=statistics,
        manual_review_required=bool(warnings),
    )


def _header_text_for(
    image_bgr: np.ndarray, reader: DigitReader, layout: JianpuLayout
) -> str:
    if not isinstance(reader, RapidOCRDigitReader):
        return ""
    first = min(layout.systems, key=lambda system: system.cy)
    return _header_text(
        image_bgr,
        reader=reader,
        first_cy=first.cy,
        bar_height=first.bar_height,
    )
