"""Image preparation for score recognition.

The preprocessor keeps the original file untouched and writes one prepared PNG
per page into a caller-provided directory.  It deliberately avoids aggressive
binarisation or denoising: Audiveris performs its own binarisation, and heavy
pre-processing makes recognition quality harder to attribute.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
PDF_SUFFIXES = {".pdf"}
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | PDF_SUFFIXES

MIN_LONG_SIDE = 1200
MAX_UPSCALE = 3.0
MIN_DESKEW_ANGLE = 0.75
MAX_DESKEW_ANGLE = 4.0
DESKEW_STEP = 0.5


class ImagePreparationError(RuntimeError):
    """Raised when an input cannot be turned into a readable page image."""


@dataclass(frozen=True)
class PreparedImage:
    source: Path
    pages: tuple[Path, ...]
    warnings: tuple[str, ...] = ()
    metadata: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "source": str(self.source),
            "pages": [str(page) for page in self.pages],
            "warnings": list(self.warnings),
            "metadata": dict(self.metadata),
        }


def prepare_image(
    source: str | Path,
    out_dir: str | Path,
    *,
    dpi: int = 300,
    max_pages: int = 6,
) -> PreparedImage:
    """Normalise an image or PDF into page PNGs suitable for Audiveris."""
    source_path = Path(source).expanduser().resolve()
    if not source_path.exists():
        raise ImagePreparationError(f"input file does not exist: {source_path}")
    suffix = source_path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ImagePreparationError(
            f"unsupported input type {suffix!r}; expected one of "
            + ", ".join(sorted(SUPPORTED_SUFFIXES))
        )
    if dpi < 72:
        raise ImagePreparationError("dpi must be >= 72")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    metadata: dict[str, object] = {"dpi": dpi, "source_suffix": suffix}

    if suffix in PDF_SUFFIXES:
        pages, page_meta = _render_pdf(source_path, dpi=dpi, max_pages=max_pages)
        metadata.update(page_meta)
        source_type = "pdf"
    else:
        with Image.open(source_path) as image:
            pages = [ImageOps.exif_transpose(image).convert("L")]
        source_type = "image"

    written: list[Path] = []
    for index, page in enumerate(pages, start=1):
        prepared, page_warnings = _prepare_page(page)
        warnings.extend(page_warnings)
        target = out / f"{source_path.stem}-p{index}-prepared.png"
        prepared.save(target)
        written.append(target)
        metadata.setdefault("pages", []).append(  # type: ignore[union-attr]
            {"page": index, "size": prepared.size}
        )

    metadata["source_type"] = source_type
    if source_type == "image":
        metadata["page_count"] = 1
    return PreparedImage(
        source=source_path,
        pages=tuple(written),
        warnings=tuple(warnings),
        metadata=metadata,
    )


def _render_pdf(path: Path, *, dpi: int, max_pages: int) -> tuple[list[Image.Image], dict[str, object]]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - dependency is documented
        raise ImagePreparationError(
            "PDF input requires pypdfium2; install it with `uv sync`"
        ) from exc

    pdf = pdfium.PdfDocument(str(path))
    count = len(pdf)
    if count == 0:
        raise ImagePreparationError(f"PDF contains no pages: {path}")
    if count > max_pages:
        raise ImagePreparationError(
            f"PDF has {count} pages, more than the {max_pages}-page preview limit"
        )
    scale = dpi / 72
    pages = [pdf[index].render(scale=scale).to_pil().convert("L") for index in range(count)]
    return pages, {"page_count": count, "pdf_pages": count}


def _prepare_page(page: Image.Image) -> tuple[Image.Image, list[str]]:
    warnings: list[str] = []
    image = page.convert("L")
    width, height = image.size
    long_side = max(width, height)
    if long_side < MIN_LONG_SIDE:
        factor = min(MAX_UPSCALE, MIN_LONG_SIDE / max(1, long_side))
        image = image.resize(
            (round(width * factor), round(height * factor)), Image.Resampling.LANCZOS
        )
        warnings.append(
            f"input is small ({width}x{height}); upscaled by {factor:.2f} for recognition"
        )

    angle = _estimate_skew(image)
    if abs(angle) >= MIN_DESKEW_ANGLE:
        image = image.rotate(
            angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255
        )
        warnings.append(f"deskewed by {angle:+.1f} degrees")

    image = _crop_content(image)
    return image, warnings


def _estimate_skew(image: Image.Image) -> float:
    """Return a small rotation angle (degrees) that maximises text-line contrast."""
    sample = image.copy()
    sample.thumbnail((900, 900))
    best_angle = 0.0
    best_score = -1.0
    angle = -MAX_DESKEW_ANGLE
    while angle <= MAX_DESKEW_ANGLE + 1e-9:
        rotated = sample.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
        rotated = rotated.crop((0, rotated.height // 4, rotated.width, rotated.height * 3 // 4))
        score = _row_variance(rotated)
        if score > best_score:
            best_score = score
            best_angle = angle
        angle += DESKEW_STEP
    return round(best_angle, 1)


def _row_variance(image: Image.Image) -> float:
    import numpy as np

    pixels = np.asarray(image, dtype=np.float32)
    ink = 255.0 - pixels
    rows = ink.mean(axis=1)
    return float(rows.var())


@dataclass(frozen=True)
class StaffEstimate:
    """How many five-line staves an image appears to contain."""

    staves: int
    lines: int
    interline: float

    def as_dict(self) -> dict[str, object]:
        return {
            "staves": self.staves,
            "lines": self.lines,
            "interline": round(self.interline, 2),
        }


def estimate_staff_count(image: str | Path, *, min_line_ratio: float = 0.35) -> StaffEstimate:
    """Count five-line staff groups from horizontal ink projection.

    This is a heuristic used only to flag "the image looks like a grand staff
    but recognition returned one staff".  It deliberately does not try to be a
    full staff detector.
    """
    import numpy as np

    with Image.open(image) as opened:
        gray = ImageOps.exif_transpose(opened).convert("L")
    pixels = np.asarray(gray)
    width = pixels.shape[1]
    if width == 0:
        return StaffEstimate(staves=0, lines=0, interline=0.0)
    dark_rows = (pixels < 128).sum(axis=1)
    candidate = dark_rows >= max(20, int(width * min_line_ratio))

    bands: list[tuple[int, int]] = []
    start: int | None = None
    for index, is_line in enumerate(candidate):
        if is_line and start is None:
            start = index
        elif not is_line and start is not None:
            bands.append((start, index - 1))
            start = None
    if start is not None:
        bands.append((start, len(candidate) - 1))

    if not bands:
        return StaffEstimate(staves=0, lines=0, interline=0.0)
    centers = [(top + bottom) / 2.0 for top, bottom in bands]
    if len(centers) < 5:
        return StaffEstimate(staves=0, lines=len(centers), interline=0.0)

    gaps = np.diff(centers)
    interline = float(np.median(gaps))
    if interline <= 0:
        return StaffEstimate(staves=0, lines=len(centers), interline=0.0)

    groups: list[list[float]] = [[centers[0]]]
    for gap, center in zip(gaps, centers[1:], strict=False):
        if gap > interline * 2.0:
            groups.append([])
        groups[-1].append(center)
    staves = sum(1 for group in groups if len(group) >= 4)
    return StaffEstimate(staves=staves, lines=len(centers), interline=interline)


def _crop_content(image: Image.Image) -> Image.Image:
    gray = image.convert("L")
    mask = gray.point(lambda value: 255 if value < 245 else 0)
    bbox = mask.getbbox()
    if bbox is None:
        raise ImagePreparationError("page appears blank")
    pad = max(16, round(min(image.size) * 0.02))
    box = (
        max(0, bbox[0] - pad),
        max(0, bbox[1] - pad),
        min(image.width, bbox[2] + pad),
        min(image.height, bbox[3] + pad),
    )
    cropped = image.crop(box)
    if cropped.width < 50 or cropped.height < 30:
        raise ImagePreparationError(
            f"content area is too small ({cropped.width}x{cropped.height})"
        )
    return cropped
