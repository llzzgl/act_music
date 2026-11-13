"""Developer probe: parse every fixture and print the resulting SongScore."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.music.musicxml_parser import parse_musicxml  # noqa: E402

FIXTURES = ROOT / "backend" / "tests" / "fixtures" / "musicxml"


def main() -> int:
    failures = 0
    for path in sorted(FIXTURES.glob("*.musicxml")):
        result = parse_musicxml(path)
        print(f"== {path.name}")
        for error in result.errors:
            failures += 1
            print(f"  ERROR: {error}")
        for warning in result.warnings:
            print(f"  warn: {warning}")
        score = result.song_score
        if score is None:
            continue
        print(
            f"  key={score.key} tempo={score.tempo:g} ts={score.time_signature} "
            f"bars={score.total_bars} beats={score.total_beats:g}"
        )
        print(
            f"  parts={[p.part_id for p in score.parts]} "
            f"ts_events={[(e.beat, str(e.time_signature)) for e in score.time_signature_events]} "
            f"tempo_map={[(m.beat, m.bpm) for m in score.tempo_map]}"
        )
        for measure in score.measures:
            starts = ",".join(f"{n.pitch}@{n.start_beat:g}+{n.duration:g}" for n in measure.notes)
            print(
                f"  bar {measure.measure_number} src={measure.source_measure_number} "
                f"@{measure.start_beat:g} dur={measure.duration:g} [{starts}]"
            )
        for rest in score.rests:
            print(f"  rest @{rest.start_beat:g}+{rest.duration:g} staff={rest.staff_id} voice={rest.voice_id}")
        merged = score.performance_notes()
        if len(merged) != len(score.notes):
            print(f"  tied: {len(score.notes)} notated -> {len(merged)} sounding")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
