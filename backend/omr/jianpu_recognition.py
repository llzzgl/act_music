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
from backend.music.theory import key_fifths, parse_key_name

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
        xs = sorted({round(bar.cx, 1) for bar in self.barlines})
        if not xs:
            return []
        # Jianpu systems do not always start with a barline: the first measure
        # can begin at the left margin.  Likewise a final note may sit after the
        # last barline (e.g. a closing note without a trailing barline).
        if self.digits and min(digit.cx for digit in self.digits) < xs[0] - 1:
            xs.insert(0, 0.0)
        if self.digits and max(digit.cx for digit in self.digits) > xs[-1] + 1:
            xs.append(float(self.width))
        spans: list[_BarSpan] = []
        for index in range(len(xs) - 1):
            spans.append(_BarSpan(index + 1, xs[index], xs[index + 1]))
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
    return [group for group in groups if len(group) >= 2]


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

    def read_lines(self, image_bgr: np.ndarray) -> list[tuple[str, float]]:
        """Run full OCR (detection + recognition) and return text lines."""
        result = self._engine(image_bgr)
        items = result[0] if isinstance(result, tuple) else result
        lines: list[tuple[str, float]] = []
        for item in items or []:
            if len(item) >= 3:
                lines.append((str(item[1]).strip(), float(item[2])))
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
            min_digit_h = max(6.0, bar_h * 0.22)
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

            dots = [
                glyph
                for glyph in small
                if abs(glyph.cy - cy) <= bar_h * 0.65
                and glyph.w <= max(8.0, bar_h * 0.22)
                and glyph.h <= max(8.0, bar_h * 0.22)
            ]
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
            merged = _merge_horizontal_lines(
                local_lines, max_gap=max(3.0, bar_h * 0.10)
            )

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
            _assign_underlines(system, warnings)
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
            centered = abs(dot.cx - digit.cx) <= max(3.0, 0.75 * digit.w)
            if centered and dot.cy < digit.cy:
                gap = digit.y - dot.cy
                if 0 <= gap <= max(10.0, 1.2 * digit.h):
                    candidates.append((gap, digit, "high"))
            elif centered and dot.cy > digit.cy:
                gap = dot.cy - digit.bottom
                if 0 <= gap <= max(10.0, 1.2 * digit.h):
                    candidates.append((gap, digit, "low"))
            elif dot.cx > digit.cx:
                right_gap = dot.x - digit.right
                in_lower_half = (
                    digit.y + digit.h * 0.35
                    <= dot.cy
                    <= digit.y + digit.h * 1.15
                )
                if in_lower_half and right_gap <= max(8.0, 0.9 * digit.w):
                    candidates.append((right_gap + 100.0, digit, "dot"))
        if not candidates:
            warnings.append(
                f"unassigned dot at ({dot.cx:.0f},{dot.cy:.0f})"
            )
            continue
        _penalty, digit, kind = min(candidates, key=lambda item: item[0])
        if kind == "high":
            digit.high_dots += 1
        elif kind == "low":
            digit.low_dots += 1
        else:
            digit.dotted = True


def _assign_underlines(system: _System, warnings: list[str]) -> None:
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
        digit.underlines = min(layers, 4)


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

        for system in layout.systems:
            _assign_dashes(system)
            spans = system.spans
            if not spans:
                warnings.append(
                    f"system at y={system.cy:.0f}: no complete bar found"
                )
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
                    start_beat += bar_beats
                    continue

                events: list[tuple[_Glyph, float]] = []
                for digit in sorted(digits, key=lambda item: item.cx):
                    if digit.label == "?":
                        warnings.append(
                            f"bar {bar_number}: unread digit at "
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
                    start_beat += bar_beats
                    continue

                if abs(total - bar_beats) > 0.01:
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
                rest_events: list[Rest] = []
                for index, (digit, duration) in enumerate(events):
                    if total < bar_beats and index == len(events) - 1:
                        duration += bar_beats - total
                    remaining = start_beat + bar_beats - cursor
                    duration = min(duration, remaining)
                    if duration <= 1e-6:
                        continue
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
                    cursor += duration

                measure = Measure(
                    measure_number=bar_number,
                    start_beat=start_beat,
                    duration=bar_beats,
                    notes=tuple(note_events),
                )
                measures.append(measure)
                all_notes.extend(note_events)
                rests.extend(rest_events)
                start_beat += bar_beats

        if not measures:
            raise JianpuRecognitionError("no bars could be parsed from the image")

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
            "rests": len(rests),
            "base_octave": self.base_octave,
            "digits": sum(len(system.digits) for system in layout.systems),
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
# Public adapter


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
    statistics = {
        "parts": 1,
        "staves": ["P1:1"],
        "measures": len(parsed.score.measures),
        "notes": len(parsed.score.notes),
        "rests": len(parsed.score.rests),
        "duration_beats": parsed.score.total_beats,
    }
    status = RecognitionStatus.OK if parsed.score.notes else RecognitionStatus.FAILED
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
        song_score=parsed.score,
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
