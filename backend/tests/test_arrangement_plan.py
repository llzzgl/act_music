"""Phase A arrangement-plan tests: theory labels, cadences and density hints."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.models.arrangement_plan import ArrangementPlan
from backend.models.song_score import (
    ArrangementConfig,
    Chord,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
)
from backend.music.musicxml_parser import parse_musicxml
from backend.music.phrase_analysis import build_arrangement_plan

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def _score(
    chords: list[tuple[str, int, str, int | None]],
    melody: list[int],
    *,
    key: str = "A major",
) -> SongScore:
    """Build a tiny equal-bar score with one whole-note melody per bar."""
    if len(chords) != len(melody):
        raise ValueError("each test bar needs one chord and one melody note")
    time_signature = TimeSignature(4, 4)
    notes = tuple(
        MusicNote(pitch, index * 4.0, 4.0) for index, pitch in enumerate(melody)
    )
    measures = tuple(
        Measure(index + 1, index * 4.0, 4.0, notes=(note,))
        for index, note in enumerate(notes)
    )
    chord_windows = tuple(
        Chord(symbol, root, quality, index * 4.0, 4.0, bass_pc=bass)
        for index, (symbol, root, quality, bass) in enumerate(chords)
    )
    return SongScore(
        song_id="plan-test",
        title="Plan test",
        key=key,
        tempo=80.0,
        time_signature=time_signature,
        tempo_map=(TempoMark(0.0, 80.0),),
        measures=measures,
        sections=(Section("body", 1, len(measures)),),
        chords=chord_windows,
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=len(measures)),
        notes=notes,
    )


def test_roman_numerals_functions_and_pac() -> None:
    score = _score(
        [("A", 9, "maj", None), ("D", 2, "maj", None), ("E", 4, "maj", None), ("A", 9, "maj", None)],
        [69, 69, 71, 69],
    )

    plan = build_arrangement_plan(score, phrase_bars=4)

    assert isinstance(plan, ArrangementPlan)
    assert plan.mode == "major"
    assert plan.total_bars == 4
    phrase = plan.phrases[0]
    assert [chord.roman for chord in phrase.chords] == ["I", "IV", "V", "I"]
    assert [chord.function for chord in phrase.chords] == ["T", "S", "D", "T"]
    assert phrase.cadence == "PAC"
    assert phrase.cadence_bar == 4
    assert phrase.melody_final == "A4"
    assert 0.0 <= phrase.tension <= 1.0
    assert 0.5 <= phrase.suggested_hd <= 3.0
    assert 1 <= phrase.suggested_vd <= 4


def test_slash_chord_and_half_cadence() -> None:
    score = _score(
        [("A", 9, "maj", None), ("E/A", 4, "maj", 9)],
        [69, 69],
    )

    phrase = build_arrangement_plan(score, phrase_bars=2).phrases[0]

    slash = phrase.chords[-1]
    assert slash.roman == "V/A"
    assert slash.function == "D"
    assert slash.bass_pc == 9
    assert slash.inversion == 0
    assert phrase.cadence == "HC"


def test_seventh_chord_inversion_figure() -> None:
    score = _score(
        [("A", 9, "maj", None), ("E7/G#", 4, "dom7", 8)],
        [69, 69],
    )

    chord = build_arrangement_plan(score, phrase_bars=2).phrases[0].chords[-1]

    assert chord.roman == "V65"
    assert chord.function == "D"
    assert chord.inversion == 1


def test_minor_key_labels_and_pac() -> None:
    score = _score(
        [("Am", 9, "min", None), ("E", 4, "maj", None), ("Am", 9, "min", None)],
        [69, 71, 69],
        key="A minor",
    )

    plan = build_arrangement_plan(score, phrase_bars=3)

    assert plan.mode == "natural_minor"
    assert plan.key == "A minor"
    assert [chord.roman for chord in plan.phrases[0].chords] == ["i", "V", "i"]
    assert plan.phrases[0].cadence == "PAC"


def test_iac_when_melody_does_not_land_on_tonic() -> None:
    score = _score(
        [("E", 4, "maj", None), ("A", 9, "maj", None)],
        [71, 71],
    )

    phrase = build_arrangement_plan(score, phrase_bars=2).phrases[0]

    assert phrase.cadence == "IAC"
    assert phrase.melody_final == "B4"


def test_phrases_get_an_arch_and_json_serializable_dict() -> None:
    score = _score(
        [
            ("A", 9, "maj", None),
            ("D", 2, "maj", None),
            ("E", 4, "maj", None),
            ("A", 9, "maj", None),
            ("A", 9, "maj", None),
            ("D", 2, "maj", None),
            ("E", 4, "maj", None),
            ("A", 9, "maj", None),
        ],
        [69] * 8,
    )

    plan = build_arrangement_plan(score, phrase_bars=2)
    payload = plan.as_dict()

    assert len(plan.phrases) == 4
    assert plan.phrases[0].suggested_hd <= plan.phrases[1].suggested_hd
    assert payload["phrase_bars"] == 2
    assert payload["phrases"][1]["cadence"] == "PAC"
    assert "A" == payload["phrases"][0]["chords"][0]["symbol"]
    # The CLI serializes this with json.dumps, so it must not leak dataclasses.
    json.dumps(payload)


def test_musicxml_fixture_plan_uses_inferred_chords() -> None:
    parsed = parse_musicxml(FIXTURES / "c_major_basic.musicxml")
    assert parsed.errors == ()
    assert parsed.song_score is not None

    plan = build_arrangement_plan(parsed.song_score, phrase_bars=2)

    assert plan.total_bars == 2
    assert [chord.roman for chord in plan.phrases[0].chords] == ["I", "V"]
    assert plan.phrases[0].cadence == "HC"


def test_empty_score_is_rejected() -> None:
    score = replace(_score([("A", 9, "maj", None)], [69]), measures=())
    with pytest.raises(ValueError, match="empty score"):
        build_arrangement_plan(score)
