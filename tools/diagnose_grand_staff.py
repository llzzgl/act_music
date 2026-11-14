"""Diagnose where grand-staff notes disappear (evidence tool, not product code)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from music21 import converter

from backend.music.musicxml_parser import _configure_music21_cache, parse_musicxml

_configure_music21_cache()

ROOT = Path(__file__).resolve().parents[1]
MXL = ROOT / "storage" / "worktmp" / "aud-all" / "grand_staff-p1.mxl"
REFERENCE = ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "grand_staff.musicxml"


def show_music21(label: str, path: Path) -> None:
    print(f"\n== {label}: {path.name} ==")
    score = converter.parse(str(path))
    for part in score.parts:
        print(f"part {part.id!r} name={part.partName!r} measures={len(part.getElementsByClass('Measure'))}")
        for note in part.recurse().notes:
            pitches = note.pitches if hasattr(note, "pitches") else [note.pitch]
            staff = getattr(note, "staffNumber", None)
            print(
                f"  offset={note.getOffsetInHierarchy(score):6.2f} "
                f"ql={note.duration.quarterLength:4.2f} staff={staff} "
                f"pitches={[p.midi for p in pitches]}"
            )


def show_parser(label: str, path: Path) -> None:
    print(f"\n== parser({label}) ==")
    result = parse_musicxml(path)
    print("errors:", result.errors)
    print("warnings:", result.warnings[:4])
    score = result.song_score
    if score is None:
        return
    print("parts:", [(p.part_id, p.name, p.staff_ids) for p in score.parts])
    print("notes:", len(score.notes))
    for note in sorted(score.all_notes, key=lambda n: (n.start_beat, n.pitch)):
        print(
            f"  {note.pitch:3d} start={note.start_beat:5.2f} dur={note.duration:4.2f} "
            f"part={note.part_id} staff={note.staff_id} voice={note.voice_id}"
        )


def show_mxl_xml() -> None:
    print("\n== raw MusicXML (Audiveris) ==")
    with zipfile.ZipFile(MXL) as archive:
        names = [name for name in archive.namelist() if name.endswith(".xml")]
        text = archive.read(names[0]).decode("utf-8")
    for line in text.splitlines():
        if any(tag in line for tag in ("<part ", "<staves>", "<staff>", "<step>", "<octave>")):
            print(line.strip())


if __name__ == "__main__":
    show_music21("reference", REFERENCE)
    show_music21("audiveris", MXL)
    show_mxl_xml()
    show_parser("reference", REFERENCE)
    show_parser("audiveris", MXL)
