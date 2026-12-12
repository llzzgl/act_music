"""Visual symbol localization and bounding-box evidence extractor.

Prioritizes actual connected-component / symbol-cluster OCR bounding boxes and
Dolce native SVG coordinates rather than naive equal-width bar slicing, while
preserving original image-space coordinates for UI click-to-locate.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from backend.models.score_verification import VisualBBox, VisualSymbolEvidence
from backend.models.song_score import SongScore


class VisualValidator:
    """Extract and organize coordinate-preserving visual evidence for Jianpu and Staff scores."""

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

    def _extract_jianpu_from_image(
        self, score: SongScore, image_path: Path
    ) -> dict[tuple[int, int], VisualSymbolEvidence]:
        if not image_path.is_file():
            return {}
        try:
            import cv2  # type: ignore
            import numpy as np  # type: ignore
        except Exception:
            return {}

        img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return {}

        h, w = img.shape[:2]
        _, bw = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        # Locate melody rows using horizontal ink projection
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

        # Merge closely spaced bands (e.g. digits + underlines + octave dots)
        merged_bands: list[tuple[int, int]] = []
        for y0, y1 in raw_bands:
            if merged_bands and y0 - merged_bands[-1][1] <= max(6, int(h * 0.01)):
                merged_bands[-1] = (merged_bands[-1][0], y1)
            else:
                merged_bands.append((y0, y1))

        # Detect barlines inside each band
        bar_rects: list[tuple[int, int, int, int]] = []
        for y0, y1 in merged_bands:
            band = bw[y0:y1, :]
            bh = y1 - y0
            if bh < 14:
                continue
            col_frac = (band > 0).sum(axis=0) / float(bh)
            bar_cols = [x for x in range(w) if col_frac[x] >= 0.55]
            clusters: list[int] = []
            for x in bar_cols:
                if not clusters or x - clusters[-1] > 4:
                    clusters.append(x)
            if len(clusters) >= 2:
                for x0, x1 in zip(clusters[:-1], clusters[1:]):
                    if x1 - x0 >= 18:
                        bar_rects.append((x0, y0, x1, y1))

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

            # Connected-component OCR symbol-box detection
            digit_boxes = self._detect_jianpu_digit_boxes(patch, x_offset=x0, y_offset=y0)
            use_ocr_boxes = len(digit_boxes) == n_notes
            source_method = "ocr_symbol_box" if use_ocr_boxes else "bar_slot_fallback"

            for note_idx in range(n_notes):
                if use_ocr_boxes:
                    d_box = digit_boxes[note_idx]
                    sx0 = max(x0, int(d_box.x) - 4)
                    sx1 = min(x1, int(d_box.x + d_box.width) + 6)
                else:
                    slot_w = pw / max(1, n_notes)
                    sx0 = x0 + int(note_idx * slot_w)
                    sx1 = x0 + int((note_idx + 1) * slot_w)
                    d_box = VisualBBox(
                        x=float(sx0 + 2),
                        y=float(y0 + ph * 0.2),
                        width=float(max(4, sx1 - sx0 - 4)),
                        height=float(max(6, ph * 0.45)),
                    )

                ev = self._analyze_jianpu_slot(
                    bw=bw,
                    digit_box=d_box,
                    sx0=sx0,
                    sx1=sx1,
                    y0=y0,
                    y1=y1,
                    bar_number=measure.measure_number,
                    note_index=note_idx,
                    source_method=source_method,
                )
                out[(measure.measure_number, note_idx)] = ev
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
                # Filter out vertical barlines at edges
                if cw <= 3 and ch > ph * 0.75:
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
        # Merge overlapping horizontal fragments belonging to the same glyph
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

    def _analyze_jianpu_slot(
        self,
        *,
        bw: Any,
        digit_box: VisualBBox,
        sx0: int,
        sx1: int,
        y0: int,
        y1: int,
        bar_number: int,
        note_index: int,
        source_method: str,
    ) -> VisualSymbolEvidence:
        import cv2  # type: ignore

        dy0 = max(y0, int(digit_box.y))
        dy1 = min(y1, int(digit_box.y + digit_box.height))
        above_band = bw[y0:dy0, sx0:sx1]
        below_band = bw[dy1:y1, sx0:sx1]

        octave_above_boxes: list[VisualBBox] = []
        if above_band.size > 0:
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(above_band, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if 2 <= area <= 140 and cw <= 14 and ch <= 14:
                    octave_above_boxes.append(
                        VisualBBox(float(sx0 + cx), float(y0 + cy), float(cw), float(ch))
                    )

        underline_boxes: list[VisualBBox] = []
        octave_below_boxes: list[VisualBBox] = []
        if below_band.size > 0:
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(below_band, connectivity=8)
            slot_w = max(1, sx1 - sx0)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if cw >= max(8, int(slot_w * 0.45)) and ch <= 6:
                    underline_boxes.append(
                        VisualBBox(float(sx0 + cx), float(dy1 + cy), float(cw), float(ch))
                    )
                elif 2 <= area <= 140 and cw <= 14 and ch <= 14:
                    octave_below_boxes.append(
                        VisualBBox(float(sx0 + cx), float(dy1 + cy), float(cw), float(ch))
                    )

        # Check right side of digit for rhythm dot
        dot_x0 = min(bw.shape[1], int(digit_box.x + digit_box.width))
        dot_x1 = min(bw.shape[1], dot_x0 + max(8, int(digit_box.width * 0.9)))
        dot_box: VisualBBox | None = None
        if dot_x1 > dot_x0 and dy1 > dy0:
            dot_patch = bw[dy0:dy1, dot_x0:dot_x1]
            n_lbl, _, st, _ = cv2.connectedComponentsWithStats(dot_patch, connectivity=8)
            for i in range(1, n_lbl):
                cx, cy, cw, ch, area = [int(v) for v in st[i]]
                if 2 <= area <= 100 and cw <= 10 and ch <= 10:
                    dot_box = VisualBBox(
                        float(dot_x0 + cx), float(dy0 + cy), float(cw), float(ch)
                    )
                    break

        underline_count = min(3, len(underline_boxes))
        has_dot = dot_box is not None
        est_dur = 1.0 / (2 ** underline_count)
        if has_dot:
            est_dur *= 1.5
        conf = 0.85 if source_method == "ocr_symbol_box" else 0.55

        return VisualSymbolEvidence(
            bar_number=bar_number,
            note_index=note_index,
            score_type="jianpu",
            digit_box=digit_box,
            octave_above_boxes=tuple(octave_above_boxes),
            octave_below_boxes=tuple(octave_below_boxes),
            underline_boxes=tuple(underline_boxes),
            dot_box=dot_box,
            underline_count=underline_count,
            octave_dots_above=len(octave_above_boxes),
            octave_dots_below=len(octave_below_boxes),
            has_dot=has_dot,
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

        # Group staff rows into 5-line systems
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
