"""Evaluate the independent hard chord dataset (dev + held-out).

Reports Top-1/Top-3, root/quality/inversion accuracy and modulation
precision/recall/boundary error. Does not modify the analyzer.

Usage:
    python tools/evaluate_hard_chords.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.music.chord_analysis import analyze_chords  # noqa: E402
from backend.music.chord_evaluation import load_annotation  # noqa: E402
from backend.music.musicxml_parser import parse_musicxml  # noqa: E402

FIXTURES = ROOT / "backend" / "tests" / "fixtures" / "chords"
REPORT = ROOT / "storage" / "reports" / "chord-hard-dataset.json"


def _selected(event) -> tuple[int, str, int]:
    bass = event.root_pc if event.bass_pc is None else event.bass_pc
    return event.root_pc, event.quality, bass


def evaluate_split(split: str) -> dict:
    annotation_dir = FIXTURES / "expected" / split
    rows = []
    for path in sorted(annotation_dir.glob("*.json")):
        annotation = load_annotation(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_musicxml(annotation.musicxml_path)
        if parsed.song_score is None:
            rows.append({"name": annotation.name, "error": "; ".join(parsed.errors)})
            continue
        analysis = analyze_chords(parsed.song_score, detect_modulation=True)
        events = analysis.events
        top1 = top3 = root_hits = quality_hits = inversion_hits = 0
        for event, label in zip(events, annotation.windows, strict=True):
            root, quality, bass = _selected(event)
            label_bass = label.bass_pc if label.bass_pc is not None else label.root_pc
            if (root, quality) in label.acceptable:
                top1 += 1
            if any((candidate.root_pc, candidate.quality) in label.acceptable for candidate in event.candidates[:3]):
                top3 += 1
            if root == label.root_pc:
                root_hits += 1
            if quality == label.quality:
                quality_hits += 1
            if bass == label_bass:
                inversion_hits += 1
        count = len(annotation.windows)
        row = {
            "name": annotation.name,
            "windows": count,
            "top1": top1 / count,
            "top3": top3 / count,
            "root": root_hits / count,
            "quality": quality_hits / count,
            "inversion": inversion_hits / count,
            "modulations": [(segment.start_beat, segment.tonic, segment.mode) for segment in analysis.modulations],
            "warnings": list(analysis.warnings),
        }
        expected_bar = raw.get("key_change_bar")
        if expected_bar is not None:
            expected_beat = (int(expected_bar) - 1) * 4.0
            detected = analysis.modulations[0].start_beat if analysis.modulations else None
            row["modulation_expected_beat"] = expected_beat
            row["modulation_detected_beat"] = detected
            row["modulation_boundary_bars"] = None if detected is None else (detected - expected_beat) / 4.0
        rows.append(row)

    counted = [row for row in rows if "top1" in row]
    windows = sum(row["windows"] for row in counted)
    return {
        "split": split,
        "phrases": len(rows),
        "windows": windows,
        "top1_accuracy": sum(row["top1"] * row["windows"] for row in counted) / windows,
        "top3_recall": sum(row["top3"] * row["windows"] for row in counted) / windows,
        "root_accuracy": sum(row["root"] * row["windows"] for row in counted) / windows,
        "quality_accuracy": sum(row["quality"] * row["windows"] for row in counted) / windows,
        "inversion_accuracy": sum(row["inversion"] * row["windows"] for row in counted) / windows,
        "rows": rows,
    }


def _modulation_stats(result: dict) -> dict:
    expected = [row for row in result["rows"] if "modulation_expected_beat" in row]
    total_phrases = len(result["rows"])
    false_positives = sum(
        1 for row in result["rows"] if "modulation_expected_beat" not in row and row.get("modulations")
    )
    detected = sum(1 for row in expected if row.get("modulation_detected_beat") is not None)
    exact = sum(1 for row in expected if row.get("modulation_detected_beat") == row.get("modulation_expected_beat"))
    errors = [
        abs(row["modulation_boundary_bars"])
        for row in expected
        if row.get("modulation_boundary_bars") is not None
    ]
    return {
        "expected": len(expected),
        "detected": detected,
        "exact_boundary": exact,
        "recall": detected / len(expected) if expected else None,
        "precision": detected / (detected + false_positives) if (detected + false_positives) else None,
        "false_positive_phrases": false_positives,
        "mean_abs_boundary_bars": sum(errors) / len(errors) if errors else None,
        "phrases": total_phrases,
    }


def main() -> None:
    results = {split: evaluate_split(split) for split in ("dev", "heldout")}
    for result in results.values():
        result["modulation"] = _modulation_stats(result)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("| split | phrases | windows | Top-1 | Top-3 | root | quality | inversion |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for split, result in results.items():
        print(
            f"| {split} | {result['phrases']} | {result['windows']} | "
            f"{result['top1_accuracy']:.3f} | {result['top3_recall']:.3f} | "
            f"{result['root_accuracy']:.3f} | {result['quality_accuracy']:.3f} | "
            f"{result['inversion_accuracy']:.3f} |"
        )
    for split, result in results.items():
        mod = result["modulation"]
        print(
            f"{split} modulation: expected={mod['expected']} detected={mod['detected']} "
            f"exact={mod['exact_boundary']} recall={mod['recall']} precision={mod['precision']} "
            f"false_positives={mod['false_positive_phrases']} mean_boundary_bars={mod['mean_abs_boundary_bars']}"
        )
    print(f"report: {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
