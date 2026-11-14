"""Generate the hard chord Dev/Held-out dataset (MusicXML + hand annotations).

The dataset is intentionally independent from the algorithm: every phrase is
written here from explicit chord symbols, and the annotation records what a
musician should hear, not what the analyzer produces. MusicXML is generated
rather than recognized so the ground truth is exact.

Usage:
    python tools/build_chord_dataset.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.music.theory import chord_pitches  # noqa: E402

CHORD_DIR = ROOT / "backend" / "tests" / "fixtures" / "chords"

PC = {
    "C": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "Eb": 3,
    "D#": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "G": 7,
    "Ab": 8,
    "G#": 8,
    "A": 9,
    "Bb": 10,
    "A#": 10,
    "B": 11,
}

# (name, split, tonic, mode, fifths, pattern, bars, passing, key_change_bar)
# bars: one or two chords per bar; each chord is (root, quality, inversion).
PHRASES: list[tuple] = [
    # ---- dev: major, block progressions ----
    ("dev_major_1451_block", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("F", "maj", 0)], [("G", "maj", 0)], [("C", "maj", 0)]], False, None),
    ("dev_major_1564_block", "dev", "G", "major", 1, "block", [[("G", "maj", 0)], [("D", "maj", 0)], [("Em", "min", 0)], [("C", "maj", 0)]], False, None),
    ("dev_major_2516_block", "dev", "F", "major", -1, "block", [[("Gm", "min", 0)], [("C", "maj", 0)], [("F", "maj", 0)], [("Dm", "min", 0)]], False, None),
    ("dev_major_1645_arpeggio", "dev", "C", "major", 0, "arpeggio", [[("C", "maj", 0)], [("Am", "min", 0)], [("F", "maj", 0)], [("G", "maj", 0)]], False, None),
    ("dev_major_1415_arpeggio", "dev", "D", "major", 2, "arpeggio", [[("D", "maj", 0)], [("G", "maj", 0)], [("D", "maj", 0)], [("A", "maj", 0)]], True, None),
    ("dev_major_1514_two_per_bar", "dev", "C", "major", 0, "block", [[("C", "maj", 0), ("F", "maj", 0)], [("C", "maj", 0), ("G", "maj", 0)], [("Am", "min", 0), ("F", "maj", 0)], [("G", "maj", 0), ("C", "maj", 0)]], False, None),
    # ---- dev: minor ----
    ("dev_minor_i_iv_V_i", "dev", "A", "minor", 0, "block", [[("Am", "min", 0)], [("Dm", "min", 0)], [("E", "maj", 0)], [("Am", "min", 0)]], False, None),
    ("dev_minor_natural_VI_III_V", "dev", "A", "minor", 0, "arpeggio", [[("Am", "min", 0)], [("F", "maj", 0)], [("C", "maj", 0)], [("Em", "min", 0)]], False, None),
    ("dev_minor_natural_i_VII_III", "dev", "D", "minor", -1, "block", [[("Dm", "min", 0)], [("C", "maj", 0)], [("F", "maj", 0)], [("Dm", "min", 0)]], False, None),
    # ---- dev: borrowed ----
    ("dev_borrowed_iv_I_V", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("Fm", "min", 0)], [("C", "maj", 0)], [("G", "maj", 0)]], False, None),
    ("dev_borrowed_bVI_bVII", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("Ab", "maj", 0)], [("Bb", "maj", 0)], [("C", "maj", 0)]], False, None),
    # ---- dev: secondary dominants ----
    ("dev_secondary_V_of_ii", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("A7", "dom7", 0)], [("Dm", "min", 0)], [("G", "maj", 0)]], False, None),
    ("dev_secondary_V_of_vi", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("E7", "dom7", 0)], [("Am", "min", 0)], [("F", "maj", 0)]], False, None),
    # ---- dev: sevenths ----
    ("dev_seventh_1451", "dev", "C", "major", 0, "block", [[("Cmaj7", "maj7", 0)], [("Fmaj7", "maj7", 0)], [("G7", "dom7", 0)], [("Cmaj7", "maj7", 0)]], False, None),
    ("dev_seventh_2516", "dev", "C", "major", 0, "arpeggio", [[("Dm7", "min7", 0)], [("G7", "dom7", 0)], [("Cmaj7", "maj7", 0)], [("Am7", "min7", 0)]], False, None),
    # ---- dev: inversions ----
    ("dev_inversion_V6", "dev", "C", "major", 0, "block", [[("C", "maj", 0)], [("G", "maj", 1)], [("Am", "min", 0)], [("F", "maj", 0)]], False, None),
    ("dev_inversion_IV6", "dev", "G", "major", 1, "arpeggio", [[("G", "maj", 0)], [("C", "maj", 1)], [("D", "maj", 0)], [("G", "maj", 0)]], False, None),
    # ---- dev: two chords per bar + dense ----
    ("dev_two_per_bar_ii_V", "dev", "C", "major", 0, "block", [[("C", "maj", 0), ("Dm", "min", 0)], [("G", "maj", 0), ("C", "maj", 0)], [("F", "maj", 0), ("G", "maj", 0)], [("C", "maj", 0), ("C", "maj", 0)]], False, None),
    ("dev_dense_block_register", "dev", "E", "major", 4, "block", [[("E", "maj", 0)], [("A", "maj", 0)], [("B", "maj", 0)], [("E", "maj", 0)]], False, None),
    ("dev_passing_tones", "dev", "A", "major", 3, "arpeggio", [[("A", "maj", 0)], [("D", "maj", 0)], [("E", "maj", 0)], [("A", "maj", 0)]], True, None),
    # ---- held-out: mixing all of the above, new keys ----
    ("held_major_1345", "heldout", "E", "major", 4, "block", [[("E", "maj", 0)], [("G#", "min", 0)], [("A", "maj", 0)], [("B", "maj", 0)]], False, None),
    ("held_major_6415", "heldout", "A", "major", 3, "arpeggio", [[("F#", "min", 0)], [("D", "maj", 0)], [("A", "maj", 0)], [("E", "maj", 0)]], False, None),
    ("held_minor_harmonic", "heldout", "E", "minor", 1, "block", [[("Em", "min", 0)], [("B", "maj", 0)], [("Em", "min", 0)], [("Am", "min", 0)]], False, None),
    ("held_minor_natural", "heldout", "B", "minor", 2, "arpeggio", [[("Bm", "min", 0)], [("A", "maj", 0)], [("G", "maj", 0)], [("F#", "min", 0)]], True, None),
    ("held_borrowed_iv", "heldout", "F", "major", -1, "block", [[("F", "maj", 0)], [("Bb", "min", 0)], [("C", "maj", 0)], [("F", "maj", 0)]], False, None),
    ("held_secondary_V_of_V", "heldout", "D", "major", 2, "block", [[("D", "maj", 0)], [("A7", "dom7", 0)], [("D", "maj", 0)], [("G", "maj", 0)]], False, None),
    ("held_sevenths", "heldout", "G", "major", 1, "arpeggio", [[("Gmaj7", "maj7", 0)], [("Em7", "min7", 0)], [("Am7", "min7", 0)], [("D7", "dom7", 0)]], False, None),
    ("held_inversions", "heldout", "Bb", "major", -2, "block", [[("Bb", "maj", 0)], [("F", "maj", 1)], [("Gm", "min", 0)], [("Eb", "maj", 1)]], False, None),
    ("held_two_per_bar", "heldout", "D", "major", 2, "block", [[("D", "maj", 0), ("Bm", "min", 0)], [("G", "maj", 0), ("A", "maj", 0)], [("D", "maj", 0), ("G", "maj", 0)], [("A", "maj", 0), ("D", "maj", 0)]], False, None),
    # modulation: 8 bars, key change at bar 5 (beat 16)
    ("held_modulation_D_to_A", "heldout", "D", "major", 2, "block",
     [[("D", "maj", 0)], [("G", "maj", 0)], [("A", "maj", 0)], [("D", "maj", 0)],
      [("A", "maj", 0)], [("D", "maj", 0)], [("E", "maj", 0)], [("A", "maj", 0)]], False, 5),
]


def _root_pc(name: str, quality: str) -> int:
    """Accept chord symbols such as C, Cm, Cmaj7, A7, Gsus4 and Bm7b5."""
    for suffix in ("maj7", "m7b5", "sus4", "sus2", "m7", "dim", "aug", "7", "m"):
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[: -len(suffix)]
            break
    return PC[name]


def _duration_units(quarters: float) -> int:
    return round(quarters * 4)


def _note_xml(pitch: int, duration: int, *, chord: bool = False) -> str:
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    name = names[pitch % 12]
    step, alter = (name[0], 1) if len(name) > 1 else (name, 0)
    octave = pitch // 12 - 1
    type_name = {16: "whole", 8: "half", 4: "quarter", 2: "eighth", 1: "16th"}[duration]
    parts = ["<note>"]
    if chord:
        parts.append("<chord/>")
    parts.append(f"<pitch><step>{step}</step>")
    if alter:
        parts.append(f"<alter>{alter}</alter>")
    parts.append(f"<octave>{octave}</octave></pitch>")
    parts.append(f"<duration>{duration}</duration><type>{type_name}</type></note>")
    return "".join(parts)


def _chord_pitches(root: int, quality: str, inversion: int, octave: int = 4) -> list[int]:
    return list(chord_pitches(root, quality, octave, inversion))


def _emit_chord(voicing: list[int], duration: int) -> str:
    return "".join(_note_xml(p, duration, chord=index > 0) for index, p in enumerate(voicing))


def _emit_bar(chords: list[tuple], pattern: str, passing: bool, bar_index: int) -> str:
    """Emit one 4/4 bar, supporting one or two chords per bar."""
    chunks: list[str] = []
    per_chord = 4.0 / len(chords)
    for root_name, quality, inversion in chords:
        root = _root_pc(root_name, quality)
        voicing = _chord_pitches(root, quality, inversion)
        if pattern == "block":
            step = 2.0 if per_chord >= 4 else 1.0
            count = int(per_chord / step)
            for _ in range(count):
                chunks.append(_emit_chord(voicing, _duration_units(step)))
        else:
            slots = 8 if len(chords) == 1 else 4
            cycle = [voicing[0], voicing[1], voicing[2], voicing[-1]]
            for slot in range(slots):
                pitch = cycle[slot % len(cycle)]
                if passing and slot == 5 and len(chords) == 1:
                    # diatonic passing tone between chord tones, not a chord tone
                    pitch = voicing[1] + 2
                chunks.append(_note_xml(pitch, 2))
    return "\n".join(chunks)


def _measure(number: int, body: str, *, tempo: bool = False, key: tuple[int, str] | None = None) -> str:
    attributes = ""
    if key is not None:
        fifths, mode = key
        attributes = (
            "<attributes><divisions>4</divisions>"
            f"<key><fifths>{fifths}</fifths><mode>{mode}</mode></key>"
            "<time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line></clef></attributes>"
        )
    sound = '<sound tempo="100"/>' if tempo else ""
    return f'<measure number="{number}">{attributes}{sound}\n{body}\n</measure>'


def build_phrase(phrase: tuple) -> tuple[str, dict]:
    name, split, tonic, mode, fifths, pattern, bars, passing, key_change_bar = phrase
    measures: list[str] = []
    windows: list[dict] = []
    for index, chords in enumerate(bars):
        key = (fifths, mode) if index == 0 else None
        measures.append(_measure(index + 1, _emit_bar(chords, pattern, passing, index), tempo=index == 0, key=key))
        primary = chords[0]
        primary_pitches = _chord_pitches(_root_pc(primary[0], primary[1]), primary[1], primary[2])
        acceptable = []
        for root_name, quality, _inversion in chords:
            pair = [_root_pc(root_name, quality), quality]
            if pair not in acceptable:
                acceptable.append(pair)
        windows.append(
            {
                "start_beat": float(index * 4),
                "duration": 4.0,
                "root_pc": _root_pc(primary[0], primary[1]),
                "quality": primary[1],
                "bass_pc": primary_pitches[0] % 12,
                "acceptable": acceptable,
            }
        )
    musicxml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 3.1 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n'
        '<score-partwise version="3.1">\n'
        f"<work><work-title>{name}</work-title></work>\n"
        '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>\n'
        f'<part id="P1">\n{"".join(measures)}\n</part>\n</score-partwise>\n'
    )
    annotation: dict = {
        "name": name,
        "musicxml": f"../../{split}/{name}.musicxml",
        "key": f"{tonic} {mode}",
        "windows": windows,
    }
    if key_change_bar is not None:
        annotation["key_change_bar"] = key_change_bar
        annotation["key_after"] = "A major" if tonic == "D" else None
    return musicxml, annotation


def main() -> None:
    for phrase in PHRASES:
        name, split = phrase[0], phrase[1]
        musicxml, annotation = build_phrase(phrase)
        (CHORD_DIR / split).mkdir(parents=True, exist_ok=True)
        (CHORD_DIR / "expected" / split).mkdir(parents=True, exist_ok=True)
        (CHORD_DIR / split / f"{name}.musicxml").write_text(musicxml, encoding="utf-8")
        (CHORD_DIR / "expected" / split / f"{name}.json").write_text(
            json.dumps(annotation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(f"wrote {len(PHRASES)} phrases (20 dev, 10 held-out)")


if __name__ == "__main__":
    main()

