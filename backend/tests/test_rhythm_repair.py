"""Tests for three-layer Jianpu rhythm repair and CV feature verification."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.song_score import TimeSignature
from backend.omr.dolce_jianpu import build_score_from_dolce_musicxml
from backend.omr.rhythm_repair import (
    NoteCVEvidence,
    VerifiedRhythmLibrary,
    extract_cv_bar_features,
    repair_bar_durations,
)


def test_silent_night_bar9_bar11_bar12_discrete_repair() -> None:
    ts_68 = TimeSignature(6, 8)
    lib = VerifiedRhythmLibrary(
        [
            [0.75, 0.25, 0.5, 1.5],
            [0.75, 0.25, 0.5, 1.5],
            [0.5, 0.5, 0.75, 0.25, 0.5],
        ]
    )

    # Bar 9: raw Dolce missed underlines -> summed to 4.25
    bar9 = repair_bar_durations(
        [1.0, 1.0, 1.5, 0.25, 0.5],
        ts_68,
        template_library=lib,
    )
    assert bar9.durations == pytest.approx((1.0, 0.5, 0.75, 0.25, 0.5))
    assert sum(bar9.durations) == pytest.approx(3.0)
    assert bar9.method in ("discrete_metric", "discrete_template")

    # Bar 11: raw Dolce missed double underlines -> summed to 3.5
    bar11 = repair_bar_durations(
        [0.75, 0.5, 0.5, 0.75, 0.5, 0.5],
        ts_68,
        template_library=lib,
    )
    assert bar11.durations == pytest.approx((0.75, 0.25, 0.5, 0.75, 0.25, 0.5))
    assert sum(bar11.durations) == pytest.approx(3.0)

    # Bar 12: raw Dolce missed trailing dot -> summed to 2.5
    bar12 = repair_bar_durations(
        [1.5, 1.0],
        ts_68,
        template_library=lib,
    )
    assert bar12.durations == pytest.approx((1.5, 1.5))
    assert sum(bar12.durations) == pytest.approx(3.0)


def test_template_library_breaks_ambiguity() -> None:
    ts_44 = TimeSignature(4, 4)
    lib = VerifiedRhythmLibrary(
        [
            [0.5, 0.5, 1.0, 2.0],
            [0.5, 0.5, 1.0, 2.0],
        ]
    )
    # Sum = 5.0 instead of 4.0: either drop 1.0->0.5 on first two or 2.0->1.0
    repaired = repair_bar_durations([1.0, 1.0, 1.0, 2.0], ts_44, template_library=lib)
    assert repaired.durations == pytest.approx((0.5, 0.5, 1.0, 2.0))
    assert repaired.method == "discrete_template"


def test_cv_evidence_biases_repair_choice() -> None:
    ts_68 = TimeSignature(6, 8)
    # Without CV, [1.5, 1.5] vs other options; with CV confirming underline on 2nd note
    cv = [
        NoteCVEvidence(underline_count=0, has_dot=False, dash_count=0, estimated_duration=1.0, confidence=0.8),
        NoteCVEvidence(underline_count=1, has_dot=False, dash_count=0, estimated_duration=0.5, confidence=0.8),
        NoteCVEvidence(underline_count=1, has_dot=True, dash_count=0, estimated_duration=0.75, confidence=0.8),
        NoteCVEvidence(underline_count=2, has_dot=False, dash_count=0, estimated_duration=0.25, confidence=0.8),
        NoteCVEvidence(underline_count=1, has_dot=False, dash_count=0, estimated_duration=0.5, confidence=0.8),
    ]
    repaired = repair_bar_durations([1.0, 1.0, 1.5, 0.25, 0.5], ts_68, cv_evidence=cv)
    assert repaired.durations == pytest.approx((1.0, 0.5, 0.75, 0.25, 0.5))
    assert repaired.cv_used is True
    assert repaired.method == "discrete_cv"


def test_extract_cv_bar_features_from_synthetic_jianpu(tmp_path: Path) -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    img = np.full((220, 620), 255, dtype=np.uint8)
    # Draw 3 barlines forming 2 bars in one melody row (y=60..115)
    for bx in (40, 310, 580):
        cv2.line(img, (bx, 62), (bx, 112), 0, 2)

    # Bar 1: 2 notes (quarter + underlined eighth with dot)
    cv2.putText(img, "5", (95, 98), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)
    cv2.putText(img, "6", (200, 98), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)
    cv2.line(img, (195, 108), (245, 108), 0, 2)  # 1 underline under 2nd slot
    cv2.circle(img, (238, 92), 3, 0, -1)  # dot

    # Bar 2: 2 notes
    cv2.putText(img, "3", (370, 98), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)
    cv2.putText(img, "1", (480, 98), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 0, 2)

    out_png = tmp_path / "jianpu_test.png"
    cv2.imwrite(str(out_png), img)

    features = extract_cv_bar_features(out_png, [2, 2])
    assert 1 in features
    assert len(features[1]) == 2
    assert features[1][1].underline_count >= 1
    assert features[1][1].has_dot is True


def test_dolce_musicxml_uses_discrete_repair_instead_of_scaling(tmp_path: Path) -> None:
    xml_text = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <work><work-title>Test 6/8</work-title></work>
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>-2</fifths></key>
        <time><beats>6</beats><beat-type>8</beat-type></time>
      </attributes>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>36</duration></note>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>12</duration></note>
      <note><pitch><step>F</step><octave>4</octave></pitch><duration>24</duration></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>72</duration></note>
    </measure>
    <measure number="2">
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>48</duration></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>48</duration></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>72</duration></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>12</duration></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>24</duration></note>
    </measure>
  </part>
</score-partwise>
"""
    xml_path = tmp_path / "test_68.musicxml"
    xml_path.write_text(xml_text, encoding="utf-8")

    result = build_score_from_dolce_musicxml(xml_path)
    score = result.song_score
    assert score is not None
    bar2_durs = [round(n.duration, 4) for n in score.measures[1].notes]
    assert bar2_durs == [1.0, 0.5, 0.75, 0.25, 0.5]
    assert any("repaired (" in w for w in result.warnings)


def test_total_beats_match_still_detects_internal_rhythm_and_rest_errors() -> None:
    ts_44 = TimeSignature(4, 4)
    # Sum is 4.0, but contains an impossible 0.375/0.625 split and a rest mismatch
    res = repair_bar_durations(
        [0.375, 0.625, 1.0, 2.0],
        ts_44,
        is_rests=[False, False, True, False],
    )
    assert res.bar_valid is True
    assert res.internal_rhythm_error is True
    assert res.requires_confirmation is True
    assert any(d.suspicious for d in res.note_diagnostics)


def test_triplet_durations_are_protected_from_forced_normalization() -> None:
    ts_44 = TimeSignature(4, 4)
    # Valid triplet (1/3 + 1/3 + 1/3 = 1.0) + 1.0 + 1.5 (sum=3.5, missing 0.5 on last note)
    raw = [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0, 1.0, 1.5]
    res = repair_bar_durations(raw, ts_44)
    assert sum(res.durations) == pytest.approx(4.0)
    assert res.protected_tuplet_indices == (0, 1, 2)
    assert res.durations[:3] == pytest.approx((1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0))
    assert res.durations[4] == pytest.approx(2.0)


def test_auto_inferred_template_cannot_override_high_confidence_cv() -> None:
    ts_44 = TimeSignature(4, 4)
    # Auto-inferred template prefers [0.5, 0.5, 1.0, 2.0]
    lib = VerifiedRhythmLibrary(
        auto_inferred_bars=[[0.5, 0.5, 1.0, 2.0], [0.5, 0.5, 1.0, 2.0]]
    )
    # High-confidence CV says first two notes are 1.0 each (no underline) and last note is 1.0 (not 2.0)
    cv = [
        NoteCVEvidence(underline_count=0, has_dot=False, dash_count=0, estimated_duration=1.0, confidence=0.9),
        NoteCVEvidence(underline_count=0, has_dot=False, dash_count=0, estimated_duration=1.0, confidence=0.9),
        NoteCVEvidence(underline_count=0, has_dot=False, dash_count=0, estimated_duration=1.0, confidence=0.9),
        NoteCVEvidence(underline_count=0, has_dot=False, dash_count=0, estimated_duration=1.0, confidence=0.9),
    ]
    # Raw [1.0, 1.0, 1.0, 2.0] -> CV strongly supports [1.0, 1.0, 1.0, 1.0] over auto template [0.5, 0.5, 1.0, 2.0]
    res = repair_bar_durations([1.0, 1.0, 1.0, 2.0], ts_44, template_library=lib, cv_evidence=cv)
    assert res.durations == pytest.approx((1.0, 1.0, 1.0, 1.0))


def test_silent_proportional_scaling_is_blocked_by_default() -> None:
    ts_44 = TimeSignature(4, 4)
    # Unsolvable with standard discrete perturbations (33 thirty-second notes summing to 4.125)
    raw = [0.125] * 33
    res = repair_bar_durations(raw, ts_44)
    assert res.scale_blocked is True
    assert res.requires_confirmation is True
    assert res.method == "unresolved_no_scaling"
    assert res.durations == pytest.approx(tuple(raw))
