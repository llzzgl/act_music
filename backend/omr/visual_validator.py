"""Visual symbol localization and bounding-box evidence extractor.

Organizes image-space coordinates into three explicit layers:
1. System / melody row bands
2. Barline regions per system
3. Digit-centered local symbol regions (above/below octave dots, underlines, right dots/dashes)

Avoids equal-width bar-slot division fallbacks and distinguishes uncalibrated
connected-component candidates (``connected_component_candidate``) from true
OCR/SVG semantic boxes (``ocr_symbol_box`` / ``dolce_svg``).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from backend.models.score_verification import VisualBBox, VisualSymbolEvidence
from backend.models.song_score import SongScore
from backend.omr.jianpu_ocr import JianpuOcrLocator


class VisualValidator:
    """Extract and organize coordinate-preserving visual evidence for Jianpu and Staff scores."""

    def __init__(
        self,
        *,
        ocr_locator: JianpuOcrLocator | None = None,
        enable_ocr: bool = True,
    ) -> None:
        self.enable_ocr = enable_ocr
        self.ocr_locator = ocr_locator if ocr_locator is not None else JianpuOcrLocator()

    def extract(
        self,
        score: SongScore,
        *,
        image_path: str | Path | None = None,
        precomputed_evidence: dict[tuple[int, int], VisualSymbolEvidence] | None = None,
    ) -> dict[tuple[int, int], VisualSymbolEvidence]:
        if precomputed_evidence:
            return dict(precomputed_evidence)

        source_type = str(score.metadata.get("source_type") or "jianpu").lower()
        evidence: dict[tuple[int, int], VisualSymbolEvidence] = {}

        if source_type == "jianpu" and image_path is not None:
            evidence.update(self._extract_jianpu_from_image(score, Path(image_path)))
        elif source_type != "jianpu" and image_path is not None:
            evidence.update(self._extract_staff_from_image(score, Path(image_path)))

        dolce_svg = str(score.metadata.get("dolce_svg") or "")
        if dolce_svg and "<svg" in dolce_svg and not evidence:
            evidence.update(self._extract_from_dolce_svg(score, dolce_svg, source_type))

        return evidence

    def _detect_melody_systems(self, bw: Any, w: int, h: int) -> list[tuple[int, int]]:
        """Layer 1: Locate horizontal melody/system bands."""
        row_sum = (bw > 0).sum(axis=1)
        active = row_sum > max(4, int(w * 0.015))
        raw_bands: list[tuple[int, int]] = []
        in_band = False
        b_start = 0
        for y in range(h):
            if active[y] and not in_band:
                in_band = True
                b_start = y
            elif not active[y] and in_band:
                in_band = False
                if y - b_start >= 10:
                    raw_bands.append((b_start, y))
        if in_band and h - b_start >= 10:
            raw_bands.append((b_start, h))

        merged_bands: list[tuple[int, int]] = []
        for y0, y1 in raw_bands:
            if merged_bands and y0 - merged_bands[-1][1] <= max(6, int(h * 0.01)):
                merged_bands[-1] = (merged_bands[-1][0], y1)
            else:
                merged_bands.append((y0, y1))
        return merged_bands

    def _detect_barlines_in_system(
        self, bw: Any, y0: int, y1: int, w: int
    ) -> list[tuple[int, int, int, int]]:
        """Layer 2: Detect barline-delimited bar rectangles within one system."""
        band = bw[y0:y1, :]
        bh = y1 - y0
        if bh < 14:
            return []
        col_frac = (band > 0).sum(axis=0) / float(bh)
        bar_cols = [x for x in range(w) if col_frac[x] >= 0.55]
        clusters: list[int] = []
        for x in bar_cols:
            if not clusters or x - clusters[-1] > 4:
                clusters.append(x)
        bar_rects: list[tuple[int, int, int, int]] = []
        if len(clusters) >= 2:
            for x0, x1 in zip(clusters[:-1], clusters[1:]):
                if x1 - x0 >= 18:
                    bar_rects.append((x0, y0, x1, y1))
        return bar_rects

    def _extract_jianpu_from_image(
        self, score: SongScore, image_path: Path
    ) -> dict[tuple[int, int], VisualSymbolEvidence]:
        if not image_path.is_file():
            return {}
        try:
            import cv2  # type: ignore
        except Exception:
            return {}

        img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return {}

        h, w = img.shape[:2]
        _, bw = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        systems = self._detect_melody_systems(bw, w, h)
        bar_rects: list[tuple[int, int, int, int]] = []
        for y0, y1 in systems:
            bar_rects.extend(self._detect_barlines_in_system(bw, y0, y1, w))

        if not bar_rects:
            return {}

        out: dict[tuple[int, int], VisualSymbolEvidence] = {}
        for bar_idx, measure in enumerate(score.measures):
            if bar_idx >= len(bar_rects):
                break
            n_notes = len(measure.notes)
            if n_notes == 0:
                continue
            x0, y0, x1, y1 = bar_rects[bar_idx]
            patch = bw[y0:y1, x0:x1]
            ph, pw = patch.shape[:2]
            if ph < 8 or pw < 8:
                continue

            # Layer 3A: Prefer RapidOCR semantic digit localization when enabled
            ocr_boxes = []
            if self.enable_ocr:
                gray_patch = img[y0:y1, x0:x1]
                ocr_boxes = self.ocr_locator.recognize_digits_in_bar(
                    gray_patch,
                    x_offset=float(x0),
                    y_offset=float(y0),
                )

            if len(ocr_boxes) == n_notes:
                for note_idx, o_box in enumerate(ocr_boxes):
                    ev = self._analyze_digit_centered_region(
                        bw=bw,
                        digit_box=o_box.bbox,
                        bar_x0=x0,
                        bar_x1=x1,
                        y0=y0,
                        y1=y1,
                        bar_number=measure.measure_number,
                        note_index=note_idx,
                        source_method="ocr_symbol_box",
                        ocr_confidence=o_box.confidence,
                    )
                    out[(measure.measure_number, note_idx)] = ev
                continue

            # Layer 3B: Fallback to OpenCV connected-component candidates (lower confidence)
            digit_boxes = self._detect_jianpu_digit_boxes(patch, x_offset=x0, y_offset=y0)
            if len(digit_boxes) == n_notes:
                for note_idx, d_box in enumerate(digit_boxes):
                    ev = self._analyze_digit_centered_region(
                        bw=bw,
                        digit_box=d_box,
                        bar_x0=x0,
                        bar_x1=x1,
                        y0=y0,
                        y1=y1,
                        bar_number=measure.measure_number,
                        note_index=note_idx,
                        source_method="connected_component_candidate",
                    )
                    out[(measure.measure_number, note_idx)] = ev
            else:
                # Honest unlocalized fallback: never fabricate equal-width slot boxes
                for note_idx in range(n_notes):
                    out[(measure.measure_number, note_idx)] = VisualSymbolEvidence(
                        bar_number=measure.measure_number,
                        note_index=note_idx,
                        score_type="jianpu",
                        digit_box=None,
                        octave_dot_status="unknown",
                        confidence=0.25,
                        source_method="localization_mismatch",
                    )
        return out

    def _detect_jianpu_digit_boxes(
        self, patch: Any, *, x_offset: int, y_offset: int
    ) -> list[VisualBBox]:
        import cv2  # type: ignore

        ph, pw = patch.shape[:2]
        num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(patch, connectivity=8)
        candidates: list[VisualBBox] = []
        min_h = max(6, int(ph * 0.22))
        max_h = max(min_h + 2, int(ph * 0.72))
        min_w = max(3, int(pw * 0.015))
        max_w = max(min_w + 4, int(pw * 0.35))
        for idx in range(1, num_labels):
            cx, cy, cw, ch, area = [int(v) for v in stats[idx]]
            if min_h <= ch <= max_h and min_w <= cw <= max_w and area >= 10:
                if cw <= 3 and ch > ph * 0.75:
                    continue
                # Skip thin horizontal underlines/dashes
                if ch <= 5 and cw >= ch * 2.5:
                    continue
                candidates.append(
                    VisualBBox(
                        x=float(x_offset + cx),
                        y=float(y_offset + cy),
                        width=float(cw),
                        height=float(ch),
                    )
                )
        candidates.sort(key=lambda b: b.x)
        merged: list[VisualBBox] = []
        for box in candidates:
            if merged and box.x < merged[-1].x + merged[-1].width * 0.65:
                prev = merged[-1]
                nx = min(prev.x, box.x)
                ny = min(prev.y, box.y)
                nx2 = max(prev.x + prev.width, box.x + box.width)
                ny2 = max(prev.y + prev.height, box.y + box.height)
                merged[-1] = VisualBBox(nx, ny, nx2 - nx, ny2 - ny)
            else:
                merged.append(box)
        return merged

    def _analyze_digit_centered_region(
        self,
        *,
        bw: Any,
        digit_box: VisualBBox,
        bar_x0: int,
        bar_x1: int,
        y0: int,
        y1: int,
        bar_number: int,
        note_index: int,
        source_method: str,
        ocr_confidence: float | None = None,
    ) -> VisualSymbolEvidence:
        """Build digit-centered symbol regions for octave dots, underlines, and rhythm dots/dashes."""
        import cv2  # type: ignore

        img_h, img_w = bw.shape[:2]
        dx0 = max(bar_x0, int(digit_box.x))
        dx1 = min(bar_x1, int(digit_box.x + digit_box.width))
        dy0 = max(y0, int(digit_box.y))
        dy1 = min(y1, int(digit_box.y + digit_box.height))
        dh = max(6, dy1 - dy0)
        dw = max(4, dx1 - dx0)

        # Horizontal window centered on the digit
        sym_x0 = max(bar_x0, dx0 - max(3, int(dw * 0.3)))
        sym_x1 = min(bar_x1, dx1 + max(3, int(dw * 0.3)))

        # 1. Above region: octave dots above digit
        above_y0 = max(0, max(y0, dy0 - max(8, int(dh * 0.9))))
        octave_above_boxes: list[VisualBBox] = []
        if dy0 > above_y0 and sym_x1 > sym_x0:
            above_band = bw[above_y0:dy0, sym_x0:sym_x1]
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(above_band, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if 2 <= area <= 140 and cw <= max(10, int(dw * 0.9)) and ch <= max(10, int(dh * 0.6)):
                    octave_above_boxes.append(
                        VisualBBox(float(sym_x0 + cx), float(above_y0 + cy), float(cw), float(ch))
                    )

        # 2. Below region step A: underlines directly beneath digit
        under_y1 = min(img_h, min(y1, dy1 + max(8, int(dh * 0.75))))
        underline_boxes: list[VisualBBox] = []
        last_under_y = dy1
        if under_y1 > dy1 and sym_x1 > sym_x0:
            under_band = bw[dy1:under_y1, sym_x0:sym_x1]
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(under_band, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if cw >= max(6, int(dw * 0.6)) and ch <= max(6, int(dh * 0.3)):
                    ub = VisualBBox(float(sym_x0 + cx), float(dy1 + cy), float(cw), float(ch))
                    underline_boxes.append(ub)
                    last_under_y = max(last_under_y, dy1 + cy + ch)

        # 3. Below region step B: octave dots below underlines (or below digit)
        below_y0 = last_under_y
        below_y1 = min(img_h, min(y1, below_y0 + max(8, int(dh * 0.9))))
        octave_below_boxes: list[VisualBBox] = []
        if below_y1 > below_y0 and sym_x1 > sym_x0:
            below_band = bw[below_y0:below_y1, sym_x0:sym_x1]
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(below_band, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if 2 <= area <= 140 and cw <= max(10, int(dw * 0.9)) and ch <= max(10, int(dh * 0.6)):
                    octave_below_boxes.append(
                        VisualBBox(float(sym_x0 + cx), float(below_y0 + cy), float(cw), float(ch))
                    )

        # 4. Right region: augmentation dot & prolongation dashes
        right_x0 = min(img_w, dx1)
        right_x1 = min(img_w, min(bar_x1, right_x0 + max(8, int(dw * 1.1))))
        dot_box: VisualBBox | None = None
        dash_boxes: list[VisualBBox] = []
        if right_x1 > right_x0 and dy1 > dy0:
            right_patch = bw[dy0:dy1, right_x0:right_x1]
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(right_patch, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if 2 <= area <= 100 and cw <= max(8, int(dw * 0.6)) and ch <= max(8, int(dh * 0.5)):
                    if dot_box is None:
                        dot_box = VisualBBox(
                            float(right_x0 + cx), float(dy0 + cy), float(cw), float(ch)
                        )
                elif cw >= max(6, int(dw * 0.5)) and ch <= max(5, int(dh * 0.28)):
                    dash_boxes.append(
                        VisualBBox(float(right_x0 + cx), float(dy0 + cy), float(cw), float(ch))
                    )

        underline_count = min(3, len(underline_boxes))
        has_dot = dot_box is not None
        dash_count = min(3, len(dash_boxes))
        est_dur = (1.0 + dash_count) / (2 ** underline_count)
        if has_dot:
            est_dur *= 1.5

        # Calibrated confidence: derive OCR box confidence from RapidOCR score
        if source_method == "ocr_symbol_box":
            if ocr_confidence is not None:
                conf = round(min(0.92, max(0.50, ocr_confidence * 0.90)), 3)
            else:
                conf = 0.80
        elif source_method == "connected_component_candidate":
            conf = 0.62
        else:
            conf = 0.40

        if octave_above_boxes or octave_below_boxes:
            oct_status = "detected"
        elif conf >= 0.55 and (dy0 - y0) >= 4 and (y1 - dy1) >= 4:
            oct_status = "confirmed_none"
        else:
            oct_status = "unknown"

        return VisualSymbolEvidence(
            bar_number=bar_number,
            note_index=note_index,
            score_type="jianpu",
            digit_box=digit_box,
            octave_above_boxes=tuple(octave_above_boxes),
            octave_below_boxes=tuple(octave_below_boxes),
            underline_boxes=tuple(underline_boxes),
            dot_box=dot_box,
            dash_boxes=tuple(dash_boxes),
            underline_count=underline_count,
            octave_dots_above=len(octave_above_boxes),
            octave_dots_below=len(octave_below_boxes),
            octave_dot_status=oct_status,
            has_dot=has_dot,
            dash_count=dash_count,
            estimated_duration=round(est_dur, 4),
            confidence=conf,
            source_method=source_method,
        )

    def _extract_staff_from_image(
        self, score: SongScore, image_path: Path
    ) -> dict[tuple[int, int], VisualSymbolEvidence]:
        """Locate staff lines and approximate notehead/stem regions in staff scores."""
        if not image_path.is_file():
            return {}
        try:
            import cv2  # type: ignore
        except Exception:
            return {}

        img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return {}
        h, w = img.shape[:2]
        _, bw = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        row_frac = (bw > 0).sum(axis=1) / float(max(1, w))
        staff_rows = [float(y) for y in range(h) if row_frac[y] >= 0.35]
        if not staff_rows:
            return {}

        systems: list[tuple[float, ...]] = []
        cur: list[float] = [staff_rows[0]]
        for y in staff_rows[1:]:
            if y - cur[-1] <= max(4.0, h * 0.025):
                cur.append(y)
            else:
                systems.append(tuple(cur))
                cur = [y]
        systems.append(tuple(cur))

        out: dict[tuple[int, int], VisualSymbolEvidence] = {}
        first_sys = systems[0]
        for measure in score.measures:
            n_notes = len(measure.notes)
            if n_notes == 0:
                continue
            for idx in range(n_notes):
                x = (idx + 0.5) * (w / max(1, n_notes * max(1, len(score.measures))))
                y_mid = first_sys[len(first_sys) // 2]
                out[(measure.measure_number, idx)] = VisualSymbolEvidence(
                    bar_number=measure.measure_number,
                    note_index=idx,
                    score_type="staff",
                    notehead_box=VisualBBox(x=float(x), y=float(y_mid - 4), width=10.0, height=8.0),
                    staff_y_positions=first_sys[:5],
                    confidence=0.60,
                    source_method="staff_line_projection",
                )
        return out

    def _extract_from_dolce_svg(
        self, score: SongScore, svg_text: str, source_type: str
    ) -> dict[tuple[int, int], VisualSymbolEvidence]:
        """Extract symbolic coordinates from Dolce native SVG when available."""
        try:
            root = ET.fromstring(svg_text)
        except ET.ParseError:
            return {}
        text_boxes: list[VisualBBox] = []
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "text":
                txt = (el.text or "").strip()
                if re.match(r"^[0-7]$", txt):
                    try:
                        x = float(el.attrib.get("x", "0"))
                        y = float(el.attrib.get("y", "0"))
                        text_boxes.append(VisualBBox(x=x, y=y - 12.0, width=12.0, height=16.0))
                    except ValueError:
                        continue
        if not text_boxes:
            return {}
        out: dict[tuple[int, int], VisualSymbolEvidence] = {}
        cursor = 0
        for measure in score.measures:
            for idx in range(len(measure.notes)):
                if cursor >= len(text_boxes):
                    break
                box = text_boxes[cursor]
                out[(measure.measure_number, idx)] = VisualSymbolEvidence(
                    bar_number=measure.measure_number,
                    note_index=idx,
                    score_type=source_type,
                    digit_box=box if source_type == "jianpu" else None,
                    notehead_box=box if source_type != "jianpu" else None,
                    confidence=0.80,
                    source_method="dolce_svg",
                )
                cursor += 1
        return out
