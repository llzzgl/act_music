"""Tests for the rule-based jianpu recognizer.

The pure parser is tested with hand-built glyphs so the suite does not need OCR
or a copyrighted score image.  A real-image test is opt-in through
``JIANPU_REFERENCE_IMAGE`` and is the manual end-to-end check used during
development.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from backend.api.schemas import RecognitionStartRequest
from backend.models.song_score import MusicNote
from backend.music.theory import parse_key_name
from backend.omr.jianpu_recognition import (
    JianpuLayout,
    JianpuParser,
    _BarSpan,
    _chord_tokens,
    _correct_label,
    _duration,
    _fix_chord_key,
    _Glyph,
    _merge_tied_notes,
    _midi_for,
    _normalize_chord_text,
    _parse_header_text,
    _System,
    extract_lyrics,
)


def _digit(x: int, label: str, **kwargs: object) -> _Glyph:
    values = {
        "kind": "digit",
        "x": x,
        "y": 100,
        "w": 10,
        "h": 20,
        "label": label,
    }
    values.update(kwargs)
    return _Glyph(**values)  # type: ignore[arg-type]


def _bar(x: float) -> _Glyph:
    return _Glyph(kind="barline", x=int(x), y=80, w=2, h=70)


def _layout(digits: list[_Glyph], barlines: list[_Glyph]) -> JianpuLayout:
    system = _System(
        barlines=barlines,
        digits=digits,
        dots=[],
        lines=[],
        cy=110.0,
        bar_height=70.0,
        width=500,
    )
    return JianpuLayout(image=np.zeros((200, 500, 3), dtype=np.uint8), systems=[system])


def test_merge_tied_notes_joins_whole_bar_repeats() -> None:
    notes = (
        MusicNote(pitch=69, start_beat=0.0, duration=4.0),
        MusicNote(pitch=69, start_beat=4.0, duration=3.0),
        MusicNote(pitch=64, start_beat=7.0, duration=1.0),
        MusicNote(pitch=69, start_beat=8.0, duration=1.0),
        MusicNote(pitch=69, start_beat=9.0, duration=1.0),
    )
    merged, joined = _merge_tied_notes(notes, bar_beats=4.0)
    assert joined == 1
    assert [note.start_beat for note in merged] == [0.0, 7.0, 8.0, 9.0]
    assert merged[0].duration == 7.0


def test_merge_tied_notes_uses_detected_arc_for_partial_bar() -> None:
    notes = (
        MusicNote(pitch=64, start_beat=3.5, duration=0.5),
        MusicNote(pitch=64, start_beat=4.0, duration=3.0),
        MusicNote(pitch=64, start_beat=7.0, duration=0.5),
    )
    without_arc, joined = _merge_tied_notes(notes, bar_beats=4.0)
    assert joined == 0
    assert len(without_arc) == 3

    with_arc, joined = _merge_tied_notes(
        notes, bar_beats=4.0, arc_tie_starts=(3.5,)
    )
    assert joined == 1
    assert [note.start_beat for note in with_arc] == [3.5, 7.0]
    assert with_arc[0].duration == 3.5


def test_duration_rules() -> None:
    plain = _digit(0, "5")
    dotted = _digit(0, "5", dotted=True)
    underlined = _digit(0, "5", underlines=1)
    double_underlined = _digit(0, "5", underlines=2)
    extended = _digit(0, "5", dashes=2)
    dotted_eighth = _digit(0, "5", dotted=True, underlines=1)

    assert _duration(plain, 4) == pytest.approx(1.0)
    assert _duration(dotted, 4) == pytest.approx(1.5)
    assert _duration(underlined, 4) == pytest.approx(0.5)
    assert _duration(double_underlined, 4) == pytest.approx(0.25)
    assert _duration(extended, 4) == pytest.approx(3.0)
    assert _duration(dotted_eighth, 4) == pytest.approx(0.75)


def test_pitch_mapping_a_major_base_octave_three() -> None:
    tonic, mode = parse_key_name("A major")
    assert mode == "major"
    assert _midi_for("1", 0, tonic, 3) == 57  # A3
    assert _midi_for("3", 0, tonic, 3) == 61  # C#4
    assert _midi_for("5", 0, tonic, 3) == 64  # E4
    assert _midi_for("1", 1, tonic, 3) == 69  # A4
    assert _midi_for("1", 2, tonic, 3) == 81  # A5
    assert _midi_for("1", -1, tonic, 3) == 45  # A2


def test_parser_builds_valid_score_with_dash_and_fill() -> None:
    digits = [
        _digit(60, "5", dashes=2),  # 5 - - : 3 beats
        _digit(130, "1"),  # 1 : 1 beat
        _digit(300, "6"),  # bare final note, padded to 4 beats
    ]
    layout = _layout(digits, [_bar(50), _bar(250), _bar(450)])
    parsed = JianpuParser(
        key="A major", tempo=80, base_octave=3, title="test"
    ).parse(layout)

    score = parsed.score
    assert len(score.measures) == 2
    assert len(score.notes) == 3
    assert score.key == "A major"
    assert score.total_beats == pytest.approx(8.0)
    assert [note.pitch for note in score.notes] == [64, 57, 66]
    assert [note.duration for note in score.notes] == [3.0, 1.0, 4.0]
    assert score.measures[0].notes[0].start_beat == pytest.approx(0.0)
    assert score.measures[1].notes[0].start_beat == pytest.approx(4.0)
    assert any("extending" in warning for warning in parsed.warnings)
    score.validate()


def test_high_and_low_octave_dots() -> None:
    digits = [
        _digit(60, "1", high_dots=2),  # A5
        _digit(120, "5", low_dots=1),  # E3
        _digit(180, "0"),  # rest
        _digit(240, "3", high_dots=1),  # C#5
    ]
    layout = _layout(digits, [_bar(50), _bar(450)])
    parsed = JianpuParser(key="A major", base_octave=3).parse(layout)
    assert [note.pitch for note in parsed.score.notes] == [81, 52, 73]
    assert len(parsed.score.rests) == 1
    assert parsed.score.measures[0].notes[0].start_beat == pytest.approx(0.0)


def test_parser_clips_overfull_bar() -> None:
    digits = [
        _digit(60, "5", underlines=1),
        _digit(90, "5", underlines=1),
        _digit(120, "5", underlines=1),
        _digit(150, "5", underlines=1),
        _digit(180, "5", underlines=1),
        _digit(210, "5", underlines=1),
        _digit(240, "5", underlines=1),
        _digit(270, "5", underlines=1),
        _digit(300, "5", underlines=1),  # 9 eighths = 4.5 beats
    ]
    layout = _layout(digits, [_bar(50), _bar(450)])
    parsed = JianpuParser(key="A major", base_octave=3).parse(layout)
    assert len(parsed.score.notes) == 8
    assert parsed.score.total_beats == pytest.approx(4.0)
    assert any("clipping" in warning for warning in parsed.warnings)


def test_header_parser_reads_key_time_and_tempo() -> None:
    header = _parse_header_text("标题\n1=A 4/4\nJ=80")
    assert header.key == "A major"
    assert str(header.time_signature) == "4/4"
    assert header.tempo == 80
    assert header.title == "标题"


def test_header_parser_defaults_with_warnings() -> None:
    header = _parse_header_text("")
    assert header.key == "C major"
    assert str(header.time_signature) == "4/4"
    assert header.tempo == 80
    assert len(header.warnings) == 3


def test_spans_include_leading_measure() -> None:
    system = _System(
        barlines=[_bar(249), _bar(449)],
        digits=[_digit(60, "5"), _digit(120, "1")],
        dots=[],
        lines=[],
        cy=110,
        bar_height=70,
        width=500,
    )
    spans = system.spans
    assert spans[0] == _BarSpan(1, 0.0, 250.0)
    assert len(spans) == 2


@pytest.mark.skipif(
    not os.environ.get("JIANPU_REFERENCE_IMAGE"),
    reason="set JIANPU_REFERENCE_IMAGE to the hand-checked jianpu photo",
)
def test_reference_image_end_to_end() -> None:
    from backend.omr.jianpu_recognition import recognize_jianpu

    path = Path(os.environ["JIANPU_REFERENCE_IMAGE"])
    result = recognize_jianpu(path)
    assert result.song_score is not None
    score = result.song_score
    assert score.key == "A major"
    assert len(score.measures) == 42
    assert len(score.notes) == 154
    assert score.notes[0].pitch == 64  # 5 in A major, base octave 3
    assert score.notes[1].pitch == 69  # i (high 1)
    # The 4/6 hole-count correction fixes the last note of line 4 m3 (6, not 4).
    assert score.measures[20].notes[-1].pitch == 66
    # Printed chord OCR prefills a complete grid (bar 14 is split in two).
    assert len(score.chords) == 43
    assert score.chords[0].symbol == "A"
    assert score.metadata["chord_grid"][0]["source"] == "printed"
    assert score.metadata["tied_notes"] == 8
    assert [c.symbol for c in score.chords[13:17]] == ["C#m", "F#m", "Bm", "E"]
    assert len(score.metadata["lyrics"]) == 18
    assert score.metadata["lyrics"][0]["bar"] == 8
    assert score.metadata["lyrics"][0]["text"] == "有敬"

    # Phase A planning is analysis-only and must work on the recognised score.
    from backend.music.phrase_analysis import build_arrangement_plan

    plan = build_arrangement_plan(score)
    assert plan.total_bars == 42
    assert len(plan.phrases) == 11
    assert plan.phrases[0].chords[1].roman == "V/A"
    assert plan.phrases[-1].cadence == "PAC"


def test_chord_text_normalization_and_tokens() -> None:
    key_pcs = {9, 11, 1, 2, 4, 6, 8}  # A major
    assert _normalize_chord_text("DLA") == "D/A"
    assert _normalize_chord_text("E/GA") == "E/G#"
    assert _normalize_chord_text("Ctm") == "C#m"
    assert _normalize_chord_text("F4m") == "F#m"
    assert _chord_tokens("CmF#m") == ["Cm", "F#m"]
    assert _chord_tokens("E/GA") == ["E/G#"]
    assert _fix_chord_key("Fm", key_pcs) == "F#m"
    assert _fix_chord_key("Cm", key_pcs) == "C#m"
    assert _fix_chord_key("E/G", key_pcs) == "E/G#"
    assert _fix_chord_key("Dm/A", key_pcs) == "Dm/A"


def test_recognition_kind_contract() -> None:
    assert RecognitionStartRequest().kind == "staff"
    assert RecognitionStartRequest(kind="jianpu").kind == "jianpu"
    assert RecognitionStartRequest(kind="auto").kind == "auto"
    with pytest.raises(ValidationError):
        RecognitionStartRequest(kind="omr")


def test_hole_count_resolves_four_six_confusion() -> None:
    assert _correct_label("4", 0.85, notch=0, holes=2) == "6"
    assert _correct_label("4", 1.0, notch=0, holes=1) == "4"
    assert _correct_label("8", 0.99, notch=0, holes=2) == "6"
    assert _correct_label("8", 0.77, notch=4, holes=2) == "3"


class _LyricReader:
    def read_line_boxes(self, image: np.ndarray):
        del image
        return [
            ("第一句歌词", 0.98, (40.0, 4.0, 260.0, 24.0)),
            ("not lyrics", 0.99, (310.0, 4.0, 380.0, 24.0)),
            ("第二句", 0.91, (320.0, 4.0, 460.0, 24.0)),
            ("低置信", 0.20, (40.0, 30.0, 200.0, 50.0)),
        ]


def test_extract_lyrics_maps_text_to_global_bars() -> None:
    system = _System(
        barlines=[_bar(100), _bar(300), _bar(500)],
        digits=[_digit(110, "5"), _digit(330, "1")],
        dots=[],
        lines=[],
        cy=100,
        bar_height=50,
        width=600,
    )
    layout = JianpuLayout(image=np.zeros((240, 600, 3), dtype=np.uint8), systems=[system])
    lyrics = extract_lyrics(layout, reader=_LyricReader())  # type: ignore[arg-type]
    assert lyrics == [
        {"bar": 1, "text": "第一句歌词", "confidence": 0.98, "line": 0},
        {"bar": 2, "text": "第二句", "confidence": 0.91, "line": 0},
    ]


def test_double_barline_clusters_into_single_boundary() -> None:
    system = _System(
        barlines=[_bar(200), _bar(205), _bar(450)],
        digits=[_digit(80, "5"), _digit(260, "1")],
        dots=[],
        lines=[],
        cy=110.0,
        bar_height=45.0,
        width=500,
    )
    spans = system.spans
    assert len(spans) == 2
    assert spans[0].x0 == 0.0
    assert 200.0 <= spans[0].x1 <= 206.0
    assert spans[1].x1 == pytest.approx(451.0)


def test_find_systems_filters_short_lyric_stroke_groups() -> None:
    from backend.omr.jianpu_recognition import _find_systems

    real1 = [_Glyph(kind="barline", x=x, y=100, w=2, h=45) for x in (50, 200, 350)]
    fake_lyric = [_Glyph(kind="barline", x=x, y=160, w=2, h=22) for x in (80, 180, 280)]
    real2 = [_Glyph(kind="barline", x=x, y=220, w=2, h=45) for x in (50, 200, 350)]
    groups = _find_systems(real1 + fake_lyric + real2, image_width=500)
    assert len(groups) == 2


def test_narrow_digit_one_gets_duration_dot() -> None:
    from backend.omr.jianpu_recognition import _assign_dots

    narrow_one = _Glyph(kind="digit", x=100, y=100, w=7, h=22, label="1")
    dot = _Glyph(kind="small", x=119, y=110, w=5, h=5)
    system = _System(
        barlines=[_bar(50), _bar(300)],
        digits=[narrow_one],
        dots=[dot],
        lines=[],
        cy=110.0,
        bar_height=45.0,
        width=400,
    )
    warnings: list[str] = []
    _assign_dots(system, warnings)
    assert narrow_one.dotted is True
    assert warnings == []


def test_score_issues_ignores_tied_rest_and_pickup_bars() -> None:
    from backend.models.song_score import (
        ArrangementConfig,
        Measure,
        Rest,
        Section,
        SongScore,
        TempoMark,
        TimeSignature,
    )
    from backend.services.recognition_service import _score_issues

    score = SongScore(
        song_id="test",
        title="test",
        key="A major",
        tempo=66.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 66.0),),
        measures=(
            Measure(1, 0.0, 4.0, notes=(MusicNote(pitch=69, start_beat=0.0, duration=8.0),)),
            Measure(2, 4.0, 4.0, notes=()),  # tied-over from bar 1
            Measure(3, 8.0, 1.5, notes=(MusicNote(pitch=64, start_beat=8.0, duration=1.5),)),
            Measure(4, 9.5, 4.0, notes=()),  # whole-bar rest
        ),
        sections=(Section("melody", 1, 4),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=4, intro_bars=0, outro_bars=0),
        notes=(
            MusicNote(pitch=69, start_beat=0.0, duration=8.0),
            MusicNote(pitch=64, start_beat=8.0, duration=1.5),
        ),
        rests=(Rest(start_beat=9.5, duration=4.0),),
        metadata={"pickup_bars": [{"bar": 3, "beats": 1.5}]},
    )
    assert _score_issues(score) == []


def test_merge_tied_notes_supports_intra_bar_arc_ties() -> None:
    from backend.omr.jianpu_recognition import _merge_tied_notes

    notes = (
        MusicNote(pitch=66, start_beat=0.0, duration=0.5),
        MusicNote(pitch=66, start_beat=0.5, duration=2.0),  # tied inside bar 1
        MusicNote(pitch=62, start_beat=2.5, duration=0.5),
        MusicNote(pitch=66, start_beat=3.0, duration=1.0),
    )
    merged, joined = _merge_tied_notes(notes, bar_beats=4.0, arc_tie_starts=(0.0,))
    assert joined == 1
    assert len(merged) == 3
    assert merged[0].duration == pytest.approx(2.5)


def test_header_parser_reads_bb_key_and_6_8_time_signature() -> None:
    header = _parse_header_text("183 平安夜\nB♭调 6/8")
    assert header.key == "Bb major"
    assert str(header.time_signature) == "6/8"


class _MultiVerseLyricReader:
    def read_line_boxes(self, image: np.ndarray):
        del image
        return [
            ("平安夜，", 0.98, (40.0, 4.0, 180.0, 22.0)),
            ("圣善夜，", 0.97, (320.0, 4.0, 460.0, 22.0)),
            ("平安夜，", 0.96, (40.0, 34.0, 180.0, 52.0)),
            ("牧羊人，", 0.95, (320.0, 34.0, 460.0, 52.0)),
            ("平安夜，", 0.94, (40.0, 64.0, 180.0, 82.0)),
            ("神子爱，", 0.93, (320.0, 64.0, 460.0, 82.0)),
        ]


def test_extract_lyrics_and_alignments_clusters_vertical_verses() -> None:
    from backend.omr.jianpu_recognition import extract_lyrics_and_alignments

    system = _System(
        barlines=[_bar(100), _bar(300), _bar(500)],
        digits=[_digit(110, "5"), _digit(330, "1")],
        dots=[],
        lines=[],
        cy=100,
        bar_height=50,
        width=600,
    )
    layout = JianpuLayout(image=np.zeros((280, 600, 3), dtype=np.uint8), systems=[system])
    lyrics, alignments = extract_lyrics_and_alignments(
        layout,
        reader=_MultiVerseLyricReader(),  # type: ignore[arg-type]
        system_note_positions=[
            [
                (110.0, 0.0, 1.0, "n1_0"),
                (330.0, 3.0, 4.0, "n2_0"),
            ]
        ],
    )
    assert lyrics == [
        {"bar": 1, "text": "平安夜，", "confidence": 0.98, "line": 0},
        {"bar": 2, "text": "圣善夜，", "confidence": 0.97, "line": 0},
        {"bar": 1, "text": "平安夜，", "confidence": 0.96, "line": 1},
        {"bar": 2, "text": "牧羊人，", "confidence": 0.95, "line": 1},
        {"bar": 1, "text": "平安夜，", "confidence": 0.94, "line": 2},
        {"bar": 2, "text": "神子爱，", "confidence": 0.93, "line": 2},
    ]
    assert len(alignments) == 18
    assert [a["syllable"] for a in alignments if a["line"] == 0] == ["平", "安", "夜，", "圣", "善", "夜，"]
    assert sorted({a["line"] for a in alignments}) == [0, 1, 2]



