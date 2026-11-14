"""Controlled OMR experiments for the four sparse fixtures (evidence tool).

Each variant changes exactly one factor and is recognised with the same
Audiveris CLI.  Results are written to storage/reports/omr-experiments.json and
no reference MusicXML is modified.
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageOps

from backend.omr.audiveris_engine import AudiverisError, audiveris_version, run_batch

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "backend" / "tests" / "fixtures" / "score_images"
OUT = ROOT / "storage" / "worktmp" / "omr-experiments"
REPORT = ROOT / "storage" / "reports" / "omr-experiments.json"

CASES = ("a_minor-p1.png", "c_over_e-p1.png", "tie_across_bar-p1.png", "time_3_4-p1.png")


def _bounding_crop(image: Image.Image, pad: int) -> Image.Image:
    gray = ImageOps.grayscale(image)
    inverted = ImageOps.invert(gray)
    box = inverted.getbbox()
    if box is None:
        return image
    left, top, right, bottom = box
    return image.crop(
        (max(0, left - pad), max(0, top - pad), min(image.width, right + pad), min(image.height, bottom + pad))
    )


def _staff_band(image: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(image).point(lambda value: 0 if value < 128 else 255)
    width, height = gray.size
    pixels = gray.load()
    rows: list[int] = []
    for y in range(height):
        dark = sum(1 for x in range(0, width, 2) if pixels[x, y] == 0)
        if dark > (width / 2) * 0.35:
            rows.append(y)
    if not rows:
        return image
    # cluster consecutive rows into staff lines
    clusters: list[list[int]] = []
    for y in rows:
        if clusters and y - clusters[-1][-1] <= 3:
            clusters[-1].append(y)
        else:
            clusters.append([y])
    if len(clusters) < 3:
        return image
    first = min(cluster[0] for cluster in clusters[:5])
    last = max(cluster[-1] for cluster in clusters[-5:])
    return image.crop((0, max(0, first - 50), width, min(height, last + 50)))


def variants(path: Path, target: Path) -> list[tuple[str, Path]]:
    with Image.open(path) as loaded:
        image = loaded.convert("RGB")
    produced: list[tuple[str, Path]] = []
    target.mkdir(parents=True, exist_ok=True)

    original = target / "A-original.png"
    image.save(original)
    produced.append(("A original", original))

    upscaled = target / "B-2x.png"
    image.resize((image.width * 2, image.height * 2), Image.LANCZOS).save(upscaled)
    produced.append(("B 2x upscale", upscaled))

    cropped = target / "C-tight-crop.png"
    _bounding_crop(image, 12).save(cropped)
    produced.append(("C tight crop", cropped))

    staff = target / "D-staff-band.png"
    _staff_band(image).save(staff)
    produced.append(("D staff band", staff))

    deskewed = target / "E-deskew-gray.png"
    gray = ImageOps.grayscale(image)
    rotated = gray.rotate(-1.0, resample=Image.BILINEAR, expand=False, fillcolor=255)
    rotated.convert("RGB").save(deskewed)
    produced.append(("E deskew -1deg + gray", deskewed))
    return produced


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    version = audiveris_version()
    records: list[dict[str, object]] = []
    for name in CASES:
        source = IMAGES / name
        for label, variant in variants(source, OUT / name.replace("-p1.png", "")):
            record: dict[str, object] = {
                "image": name,
                "variant": label,
                "variant_path": str(variant),
                "engine_version": version,
            }
            try:
                run = run_batch(variant, variant.parent / f"out-{variant.stem}", work_dir=variant.parent / "home")
                record.update(
                    exit_code=run.exit_code,
                    duration_seconds=round(run.duration_seconds, 2),
                    mxl=run.mxl_path.name if run.mxl_path else None,
                    log=run.log_path.name,
                    result="recognised" if run.mxl_path else "no MusicXML",
                )
            except AudiverisError as exc:
                record.update(exit_code=None, result="audiveris error", error=str(exc)[:300])
            records.append(record)
            print(f"{name:24s} {label:22s} {record['result']}")

    REPORT.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nreport: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
