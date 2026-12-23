"""Tests for P1 Visual Localization & Octave Accuracy."""

from __future__ import annotations

from pathlib import Path

import cv2  # type: ignore
import numpy as np
import pytest

from backend.models.score_verification import (
    IssueCategory,
    VisualBBox,
    VisualSymbolEvidence,
)
from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    with_measure_notes,
)
from backend.omr.pitch_validator import PitchValidator
from backend.omr.rhythm_repair import extract_cv_bar_features
from backend.omr.visual_validator import VisualValidator


def _make_score(
    notes_per_bar: list[list[tuple[int, float]]],
    *,
    ts: TimeSignature = TimeSignature(4, 4),
    base_octave: int | None = 4,
) -> SongScore:
    measures: list[Measure] = []
    all_notes: list[MusicNote] = []
    cursor = 0.0
    for b_idx, bar_spec in enumerate(notes_per_bar, start=1):
        b_start = cursor
        for pitch, dur in bar_spec:
            all_notes.append(MusicNote(pitch=pitch, start_beat=cursor, duration=dur))
            cursor += dur
        measures.append(Measure(measure_number=b_idx, start_beat=b_start, duration=ts.bar_beats))
    meta: dict = {"source_type": "jianpu", "engine": "dolce_jianpu"}
    if base_octave is not None:
        meta["base_octave"] = base_octave
    sc = SongScore(
        song_id="test-vis-1",
        title="Visual Test",
        key="C major",
        tempo=90.0,
        time_signature=ts,
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=with_measure_notes(tuple(measures), tuple(all_notes)),
        sections=(Section("body", 1, len(measures)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=len(measures), intro_bars=0, outro_bars=0),
        notes=tuple(all_notes),
        metadata=meta,
    )
    sc.validate()
    return sc


def test_visual_validator_digit_centered_regions_and_honest_confidence(work_dir: Path) -> None:
    # Draw a clean synthetic Jianpu bar with 2 barlines and 4 digits:
    # Digit 0 has 1 octave dot above; Digit 1 has 1 underline + 1 octave dot below;
    # Digit 2 has a right augmentation dot; Digit 3 is plain.
    img = np.full((120, 360), 255, dtype=np.uint8)
    # Barlines
    cv2.line(img, (20, 20), (20, 100), 0, 2)
    cv2.line(img, (340, 20), (340, 100), 0, 2)

    digit_xs = [60, 130, 205, 280]
    for dx in digit_xs:
        cv2.rectangle(img, (dx, 42), (dx + 14, 68), 0, -1)

    # Digit 0: octave dot above
    cv2.circle(img, (67, 28), 3, 0, -1)
    # Digit 1: underline + octave dot below
    cv2.line(img, (128, 74), (146, 74), 0, 2)
    cv2.circle(img, (137, 86), 3, 0, -1)
    # Digit 2: right dot
    cv2.circle(img, (226, 60), 3, 0, -1)

    img_path = work_dir / "synth_jianpu.png"
    cv2.imwrite(str(img_path), img)

    sc = _make_score([[(72, 1.0), (48, 0.5), (64, 1.5), (65, 1.0)]])
    ev = VisualValidator().extract(sc, image_path=img_path)

    assert len(ev) == 4
    assert ev[(1, 0)].source_method == "connected_component_candidate"
    # Uncalibrated connected components must NOT claim 0.85 ocr_symbol_box confidence
    assert ev[(1, 0)].confidence < 0.70
    assert ev[(1, 0)].octave_dots_above == 1
    assert ev[(1, 0)].octave_dot_status == "detected"

    assert ev[(1, 1)].underline_count >= 1
    assert ev[(1, 1)].octave_dots_below == 1
    assert ev[(1, 1)].octave_dot_status == "detected"

    assert ev[(1, 2)].has_dot is True
    assert ev[(1, 3)].octave_dot_status == "confirmed_none"

    # Also test localization_mismatch when expected note count doesn't match detected digits
    sc_mismatch = _make_score([[(60, 1.0), (62, 1.0), (64, 1.0)]])
    ev_mismatch = VisualValidator().extract(sc_mismatch, image_path=img_path)
    assert ev_mismatch[(1, 0)].source_method == "localization_mismatch"
    assert ev_mismatch[(1, 0)].digit_box is None
    assert ev_mismatch[(1, 0)].confidence <= 0.30
    assert ev_mismatch[(1, 0)].octave_dot_status == "unknown"


def test_visual_validator_real_jianpu_score_image() -> None:
    real_img = Path("/Users/mac/LLM_porject/曲谱/从亘古到永远.jpg")
    if not real_img.is_file():
        pytest.skip("Real score fixture not available")

    sc = _make_score(
        [
            [(60, 1.0), (62, 1.0), (64, 1.0), (65, 1.0)],
            [(67, 1.0), (65, 1.0), (64, 1.0), (62, 1.0)],
        ]
    )
    ev = VisualValidator().extract(sc, image_path=real_img)
    # Must never emit fabricated ocr_symbol_box with 0.85 confidence on raw connected components
    for item in ev.values():
        assert item.source_method in ("connected_component_candidate", "localization_mismatch")
        assert item.confidence <= 0.65

    # extract_cv_bar_features must not crash or return equal-width slots on mismatch
    cv_feats = extract_cv_bar_features(real_img, [4, 4])
    assert isinstance(cv_feats, dict)


def test_pitch_validator_three_state_octave_and_per_voice_leap() -> None:
    # Voice 1: C4 -> D4 -> E4 (smooth melody)
    # Voice 2: C3 -> G2 -> C3 (separate bass voice — must NOT cause false leap against Voice 1!)
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=48, start_beat=0.0, duration=1.0, voice=1, voice_id=2),
        MusicNote(pitch=62, start_beat=1.0, duration=1.0, voice=0, voice_id=1),
        MusicNote(pitch=43, start_beat=1.0, duration=1.0, voice=1, voice_id=2),
        MusicNote(pitch=64, start_beat=2.0, duration=2.0, voice=0, voice_id=1),
        MusicNote(pitch=48, start_beat=2.0, duration=2.0, voice=1, voice_id=2),
    )
    measures = with_measure_notes((Measure(measure_number=1, start_beat=0.0, duration=4.0),), notes)
    sc = SongScore(
        song_id="test-voice-leap",
        title="Voice Leap",
        key="C major",
        tempo=90.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=measures,
        sections=(Section("body", 1, 1),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=1, intro_bars=0, outro_bars=0),
        notes=notes,
        metadata={"source_type": "jianpu", "engine": "dolce_jianpu", "base_octave": 4},
    )
    sc.validate()
    assert not PitchValidator().validate(sc, base_octave=4)

    # confirmed_none state: note is C5 (72) while visual inspection confirmed NO octave dots
    sc_no_dot = _make_score([[(60, 1.0), (72, 1.0), (64, 2.0)]], base_octave=4)
    vis = {
        (1, 1): VisualSymbolEvidence(
            bar_number=1,
            note_index=1,
            score_type="jianpu",
            digit_box=VisualBBox(50.0, 40.0, 12.0, 20.0),
            octave_dots_above=0,
            octave_dots_below=0,
            octave_dot_status="confirmed_none",
            confidence=0.80,
            source_method="connected_component_candidate",
        )
    }
    issues = PitchValidator().validate(sc_no_dot, vis, base_octave=None)
    oct_issues = [it for it in issues if it.category is IssueCategory.OCTAVE]
    assert len(oct_issues) == 1
    assert oct_issues[0].suggested_value == 60
    assert oct_issues[0].metadata["octave_dot_status"] == "confirmed_none"
    assert oct_issues[0].metadata["base_octave_source"] == "score_metadata"
