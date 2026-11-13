"""Temporary probe: inspect how music21 represents the hand-written fixtures."""

from pathlib import Path

from music21 import converter, freezeThaw, key, meter, stream, tempo

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml"
CACHE = PROJECT_ROOT / "storage" / "worktmp" / "music21"
CACHE.mkdir(parents=True, exist_ok=True)
freezeThaw.environLocal["directoryScratch"] = str(CACHE)


def probe(path: Path) -> None:
    print("=" * 70)
    print(path.name)
    score = converter.parse(path)
    measures = score.recurse().getElementsByClass(stream.Measure)
    print("parts:", len(score.parts), "measures:", len(measures))
    for ks in score.recurse().getElementsByClass(key.KeySignature):
        as_key = ks.asKey()
        print(
            f"  keysig fifths={ks.sharps!r} mode={getattr(ks, 'mode', None)!r} "
            f"asKey={as_key.tonic.name}/{as_key.mode} "
            f"offset={ks.getOffsetInHierarchy(score)}"
        )
    for ts in score.recurse().getElementsByClass(meter.TimeSignature):
        print(f"  timesig {ts.ratioString} offset={ts.getOffsetInHierarchy(score)}")
    for mm in score.recurse().getElementsByClass(tempo.MetronomeMark):
        print(f"  tempo {mm.number!r} offset={mm.getOffsetInHierarchy(score)}")
    for m in measures:
        print(
            f"  measure {m.number!r} offset={m.getOffsetInHierarchy(score)} "
            f"dur={m.duration.quarterLength} ts={m.timeSignature}"
        )
    for n in score.recurse().notesAndRests:
        if n.isRest:
            print(
                f"  REST offset={n.getOffsetInHierarchy(score)} "
                f"ql={n.duration.quarterLength} staff={getattr(n, 'staff', None)!r}"
            )
            continue
        if hasattr(n, "pitches"):
            pitches = [p.nameWithOctave for p in n.pitches]
        else:
            pitches = [n.nameWithOctave]
        print(
            f"  NOTE {','.join(pitches)} offset={round(n.getOffsetInHierarchy(score), 6)} "
            f"ql={n.duration.quarterLength} voice={getattr(n, 'voice', None)!r} "
            f"staff={getattr(n, 'staff', None)!r} "
            f"tie={getattr(getattr(n, 'tie', None), 'type', None)}"
        )


for fixture in sorted(FIXTURES.glob("*.musicxml")):
    try:
        probe(fixture)
    except Exception as exc:  # noqa: BLE001 - probe script
        print("ERROR", fixture.name, type(exc).__name__, exc)
