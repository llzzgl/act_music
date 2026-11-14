"""Generate score-image fixtures by engraving hand-checked MusicXML references.

This is a fixture-generation tool, not product code.  Each image is produced
from the MusicXML fixture that the recognition tests use as ground truth, so
the image/reference pair is deterministic and independent of Audiveris.

Requires: LilyPond on PATH (or LILYPOND_EXE), pypdfium2, Pillow, music21.

Usage:
    python tools/engrave_fixtures.py [--out DIR] [--dpi 300] [name ...]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MUSICXML_DIR = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml"
DEFAULT_OUT = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "score_images"
SCRATCH = PROJECT_ROOT / "storage" / "worktmp" / "engrave"

# image stem -> source MusicXML, category, description
FIXTURES = {
    "c_major_basic": ("c_major_basic.musicxml", "single_staff", "C major scale, two 4/4 bars"),
    "rests_dotted": ("rests_dotted.musicxml", "single_staff", "dotted half, rests, eighth pair"),
    "accidentals": ("accidentals.musicxml", "key_signature", "G major with F sharp and F natural"),
    "time_3_4": ("time_3_4.musicxml", "time_signature", "3/4 waltz bars"),
    "time_6_8": ("time_6_8.musicxml", "time_signature", "6/8 eighths and dotted quarters"),
    "grand_staff": ("grand_staff.musicxml", "grand_staff", "two staves with backup"),
    "tie_across_bar": ("tie_across_bar.musicxml", "tie", "whole note tied across the barline"),
    "a_minor": ("a_minor.musicxml", "minor_key", "A minor melody"),
    "triplets": ("triplets.musicxml", "tuplet", "eighth-note triplet then quarters"),
    "c_over_e": ("c_over_e.musicxml", "single_staff", "C major with E in the bass"),
}


def _lilypond_exe() -> str:
    explicit = os.environ.get("LILYPOND_EXE")
    if explicit:
        return explicit
    for candidate in ("lilypond.exe", "lilypond"):
        try:
            subprocess.run([candidate, "--version"], capture_output=True, check=True, timeout=60)
            return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    raise SystemExit("LilyPond not found: put it on PATH or set LILYPOND_EXE")


def _write_lilypond(musicxml: Path, ly_path: Path) -> None:
    from music21 import converter, freezeThaw

    freezeThaw.environLocal["directoryScratch"] = str(SCRATCH / "music21")
    (SCRATCH / "music21").mkdir(parents=True, exist_ok=True)
    score = converter.parse(str(musicxml))
    score.write("lilypond", fp=str(ly_path))
    text = ly_path.read_text(encoding="utf-8")
    # music21 emits lilypond-book snippets; the preamble hides staff output.
    text = text.replace('\\include "lilypond-book-preamble.ly"', "")
    text = text.replace("\\paper { }", "")
    # A default A4 page puts the two-bar staff in a corner and prints a footer,
    # which makes the content bbox useless for Audiveris.  Use a compact page and
    # drop the tagline so the crop tightly wraps the music.
    text = re.sub(
        r"(\\version\s+\"[^\"]+\")",
        lambda m: m.group(1)
        + "\n#(set-global-staff-size 26)\n"
        + "\\paper { indent = 0\\mm line-width = 240\\mm page-top-space = 0\\mm "
        + "top-system-spacing = #'((basic-distance . 0)) }\n",
        text,
        count=1,
    )
    text = re.sub(r"\\header\s*\{", r"\\header { tagline = ##f", text, count=1)
    # music21 ends the last measure with a plain barline unless the MusicXML says
    # otherwise.  Audiveris needs a final (thick) barline to close the system,
    # so make the final bar explicit without touching the reference file.
    last = text.rfind('\\bar "|"')
    if last != -1:
        text = text[:last] + '\\bar "|."' + text[last + len('\\bar "|"'):]
    ly_path.write_text(text, encoding="utf-8")


def _compile(ly_path: Path, exe: str) -> Path:
    subprocess.run(
        [exe, "-dno-point-and-click", "-o", str(ly_path.with_suffix("")), str(ly_path)],
        check=True,
        capture_output=True,
        timeout=180,
    )
    pdf = ly_path.with_suffix(".pdf")
    if not pdf.exists():
        raise RuntimeError(f"LilyPond did not produce {pdf}")
    return pdf


def _render(pdf_path: Path, out_dir: Path, dpi: int) -> list[Path]:
    import pypdfium2 as pdfium
    from PIL import ImageOps

    pdf = pdfium.PdfDocument(str(pdf_path))
    paths: list[Path] = []
    for page_index in range(len(pdf)):
        image = pdf[page_index].render(scale=dpi / 72).to_pil().convert("L")
        bbox = ImageOps.invert(image).getbbox()
        if bbox is None:
            raise RuntimeError(f"page {page_index + 1} of {pdf_path.name} is blank")
        pad = max(20, dpi // 8)
        box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(image.width, bbox[2] + pad),
            min(image.height, bbox[3] + pad),
        )
        image = image.crop(box)
        target = out_dir / f"{pdf_path.stem}-p{page_index + 1}.png"
        image.save(target)
        paths.append(target)
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="fixture names (default: all)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dpi", type=int, default=300)
    args = parser.parse_args(argv)

    names = args.names or list(FIXTURES)
    unknown = sorted(set(names) - set(FIXTURES))
    if unknown:
        parser.error(f"unknown fixtures: {', '.join(unknown)}")

    exe = _lilypond_exe()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, object]] = {}
    if (args.out / "manifest.json").exists():
        manifest = json.loads((args.out / "manifest.json").read_text(encoding="utf-8"))

    for name in names:
        source_name, category, description = FIXTURES[name]
        source = MUSICXML_DIR / source_name
        if not source.exists():
            raise SystemExit(f"missing reference: {source}")
        ly = SCRATCH / f"{name}.ly"
        _write_lilypond(source, ly)
        pdf = _compile(ly, exe)
        images = _render(pdf, args.out, args.dpi)
        for image in images:
            manifest[image.stem] = {
                "image": image.name,
                "reference": f"../musicxml/{source_name}",
                "category": category,
                "description": description,
                "dpi": args.dpi,
            }
        print(f"{name}: {', '.join(p.name for p in images)}")

    (args.out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

