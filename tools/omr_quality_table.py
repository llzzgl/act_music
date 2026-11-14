"""Build the 10-image OMR quality table (evidence tool, not product code)."""

from __future__ import annotations

import json
from pathlib import Path

from backend.music.musicxml_parser import parse_musicxml
from backend.omr.quality import compare_with_reference

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "backend" / "tests" / "fixtures" / "score_images"
MANIFEST = FIXTURES / "manifest.json"
RECOGNISED = ROOT / "storage" / "worktmp" / "aud-all"
REPORT = ROOT / "storage" / "reports" / "omr-quality.json"


def main() -> int:
    entries = list(json.loads(MANIFEST.read_text(encoding="utf-8")).values())
    rows: list[dict[str, object]] = []
    for entry in entries:
        name = entry["image"].replace("-p1.png", "")
        mxl = RECOGNISED / f"{name}-p1.mxl"
        reference = (FIXTURES / entry["reference"]).resolve()
        row: dict[str, object] = {
            "name": name,
            "category": entry.get("category", ""),
            "description": entry.get("description", ""),
            "image": entry["image"],
            "reference": entry["reference"],
        }
        if not mxl.exists():
            parsed_ref = parse_musicxml(reference)
            row.update(
                status="failed",
                failure="No system found (Audiveris exit 1)",
                reference_notes=len(parsed_ref.song_score.notes) if parsed_ref.song_score else 0,
                recognised_notes=0,
                recall=0.0,
                onset=0.0,
                duration=0.0,
                parts=0,
                staves=0,
            )
            rows.append(row)
            continue
        parsed = parse_musicxml(mxl)
        if parsed.song_score is None:
            row.update(status="parse-failed", failure="; ".join(parsed.errors))
            rows.append(row)
            continue
        quality = compare_with_reference(str(reference), parsed.song_score)
        parts = len(parsed.song_score.parts)
        staves = len({(note.part_id, note.staff_id) for note in parsed.song_score.all_notes})
        row.update(
            status="recognised",
            reference_notes=quality.reference_notes,
            recognised_notes=quality.recognized_notes,
            recall=round(quality.note_recall, 4),
            onset=round(quality.onset_accuracy, 4),
            duration=round(quality.duration_accuracy, 4),
            key_match=quality.key_match,
            time_signature_match=quality.time_signature_match,
            parts=parts,
            staves=staves,
            missing=[note.as_dict() for note in quality.missing],
        )
        rows.append(row)
    REPORT.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")

    print("| fixture | category | result | notes (ref/rec) | recall | onset | duration | parts/staves |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in rows:
        if row["status"] == "recognised":
            result = "OK" if row.get("key_match") else "OK (key differ)"
        else:
            result = f"FAIL ({row['status']})"
        print(
            f"| {row['name']} | {row['category']} | {result} | "
            f"{row.get('reference_notes', '?')}/{row.get('recognised_notes', 0)} | "
            f"{row.get('recall', 0):.3f} | {row.get('onset', 0):.3f} | "
            f"{row.get('duration', 0):.3f} | {row.get('parts', 0)}/{row.get('staves', 0)} |"
        )
    print(f"\nreport: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
