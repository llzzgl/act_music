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
    print("parts:", len(score.parts), "measures:", len(score.recurse().getElementsByClass(stream.Measure)))
    for ks in score.recurse().getElementsByClass(key.KeySignature):
        print("  keysig fifths=%r mode=%r asKey=%s/%s offset=%s"
              % (ks.sharps, getattr(ks, "mode", None), ks.asKey().tonic.name, ks.asKey().mode,
                 ks.getOffsetInHierarchy(score)))
    for ts in score.recurse().getElementsByClass(meter.TimeSignature):
        print("  timesig %s offset=%s" % (ts.ratioString, ts.getOffsetInHierarchy(score)))
    for mm in score.recurse().getElementsByClass(tempo.MetronomeMark):
        print("  tempo %r offset=%s" % (mm.number, mm.getOffsetInHierarchy(score)))
    for m in score.recurse().getElementsByClass(stream.Measure):
        print("  measure %r offset=%s dur=%s ts=%s" % (
            m.number, m.getOffsetInHierarchy(score), m.duration.quarterLength, m.timeSignature))
    for n in score.recurse().notesAndRests:
        if n.isRest:
            print("  REST offset=%s ql=%s staff=%r" % (
                n.getOffsetInHierarchy(score), n.duration.quarterLength,
                getattr(n, "staff", None)))
            continue
        if hasattr(n, "pitches"):
            pitches = [p.nameWithOctave for p in n.pitches]
        else:
            pitches = [n.nameWithOctave]
        print("  NOTE %s offset=%s ql=%s voice=%r staff=%r tie=%s" % (
            ",".join(pitches), round(n.getOffsetInHierarchy(score), 6), n.duration.quarterLength,
            getattr(n, "voice", None), getattr(n, "staff", None),
            getattr(getattr(n, "tie", None), "type", None)))


for fixture in sorted(FIXTURES.glob("*.musicxml")):
    try:
        probe(fixture)
    except Exception as exc:  # noqa: BLE001 - probe script
        print("ERROR", fixture.name, type(exc).__name__, exc)
