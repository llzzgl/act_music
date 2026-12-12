"""Tests for P2 (Multi-Engine, Quality Evaluation, API) & 7 Acceptance Criteria."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models.score_verification import (
    EvidenceSource,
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
from backend.music.musicxml_export import export_musicxml
from backend.omr.dolce_jianpu import _fix_underlined_octave_jumps
from backend.omr.multi_engine_verifier import (
    MultiEngineVerifier,
    align_note_sequences,
    calibrate_engine_confidence,
)
from backend.omr.quality import compare_scores
from backend.omr.rhythm_repair import repair_bar_durations
from backend.omr.score_verifier import ScoreVerifier, apply_verification_decisions
from backend.storage.db import Store, connect
from backend.storage.score_codec import score_from_dict


def _make_score(
    notes_per_bar: list[list[tuple[int, float]]],
    *,
    ts: TimeSignature = TimeSignature(4, 4),
    key: str = "C major",
    engine: str = "dolce_jianpu",
    metadata: dict | None = None,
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
    meta = {"source_type": "jianpu", "engine": engine, "base_octave": 4}
    if metadata:
        meta.update(metadata)
    sc = SongScore(
        song_id="test-p2",
        title="P2 Acceptance Test",
        key=key,
        tempo=90.0,
        time_signature=ts,
        tempo_map=(TempoMark(0.0, 90.0),),
        measures=with_measure_notes(tuple(measures), tuple(all_notes)),
        sections=(Section("body", 1, len(measures)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(
            pattern="none", body_bars=len(measures), intro_bars=0, outro_bars=0
        ),
        notes=tuple(all_notes),
        metadata=meta,
    )
    sc.validate()
    return sc


def test_multi_engine_secondary_verification_and_toggle(work_dir: Path) -> None:
    # Calibration keeps engine weights distinct
    assert calibrate_engine_confidence("dolce_jianpu", 0.9) > calibrate_engine_confidence(
        "rule_based_jianpu", 0.9
    )

    # Sequence alignment aligns matching and substituted notes cleanly
    p_seq = [MusicNote(60, 0.0, 1.0), MusicNote(62, 1.0, 1.0), MusicNote(64, 2.0, 2.0)]
    s_seq = [MusicNote(60, 0.0, 1.0), MusicNote(74, 1.0, 1.0), MusicNote(64, 2.0, 2.0)]
    aligned = align_note_sequences(p_seq, s_seq)
    assert len(aligned) == 3
    assert aligned[1][0].pitch == 62 and aligned[1][1].pitch == 74

    # Synthetic score image
    import cv2  # type: ignore

    img = np.full((120, 400, 3), 255, dtype=np.uint8)
    img_path = work_dir / "score.png"
    cv2.imwrite(str(img_path), img)

    primary = _make_score(
        [[(60, 0.375), (62, 0.625), (64, 1.0), (65, 2.0)]],
    )
    vis_ev = {
        (1, 0): VisualSymbolEvidence(
            bar_number=1,
            note_index=0,
            score_type="jianpu",
            digit_box=VisualBBox(40.0, 20.0, 20.0, 30.0),
            confidence=0.88,
            source_method="ocr_symbol_box",
        )
    }
    base_report = ScoreVerifier().verify(
        primary, image_path=img_path, precomputed_visual_evidence=vis_ev
    )

    calls: list[Path] = []

    def mock_secondary(crop_path: Path) -> SongScore | None:
        calls.append(crop_path)
        return _make_score([[(60, 0.5), (62, 0.5), (64, 1.0), (65, 2.0)]])

    verifier = MultiEngineVerifier(secondary_recognizer=mock_secondary)

    # Disabled: must NOT call secondary recognizer (zero API cost)
    disabled_report = verifier.verify_suspicious_bars(
        primary, base_report, image_path=img_path, enabled=False
    )
    assert len(calls) == 0
    assert len(disabled_report.issues) == len(base_report.issues)

    # Enabled: crops only suspicious bar 1 and merges MULTI_ENGINE evidence
    enabled_report = verifier.verify_suspicious_bars(
        primary, base_report, image_path=img_path, enabled=True
    )
    assert len(calls) == 1
    assert enabled_report.metadata["secondary_verification"]["bars_checked"] == 1
    assert any(
        EvidenceSource.MULTI_ENGINE.value in it.evidence_sources
        for it in enabled_report.issues
    )


def test_quality_metrics_taxonomy_and_repeated_note_matching() -> None:
    # Repeated C4 notes: note 0 & 1 are exact, note 2 has octave error (72 vs 60),
    # note 3 has semitone error (65 vs 64), note 4 has duration error (1.0 vs 0.5).
    ref = _make_score(
        [
            [(60, 1.0), (60, 1.0), (60, 1.0), (64, 1.0)],
            [(67, 0.5), (65, 1.5), (64, 2.0)],
        ]
    )
    rec = _make_score(
        [
            [(60, 1.0), (60, 1.0), (72, 1.0), (65, 1.0)],
            [(67, 1.0), (65, 1.0), (64, 2.0)],
        ],
        metadata={
            "octave_fixes": [
                {
                    "bar": 1,
                    "start_beat": 0.0,
                    "before_pitch": 48,
                    "after_pitch": 60,
                    "applied": True,
                }
            ]
        },
    )

    q = compare_scores(ref, rec, engine="dolce_jianpu")
    assert q.engine == "dolce_jianpu"
    assert q.onset_match_tolerance == 0.15
    assert len(q.octave_errors) == 1
    assert q.octave_errors[0].expected_pitch == 60
    assert q.octave_errors[0].pitch == 72
    assert len(q.semitone_errors) == 1
    assert q.semitone_errors[0].expected_pitch == 64
    assert len(q.duration_errors) >= 1
    assert 0.0 < q.pitch_accuracy < 1.0
    assert q.octave_accuracy > q.pitch_accuracy
    assert q.strict_musical_duration_accuracy < q.duration_accuracy or q.strict_musical_duration_accuracy < 1.0
    assert q.auto_fix_precision == 1.0
    assert 0.0 <= q.bar_rhythm_integrity_rate <= 1.0
    assert q.mean_onset_beat_error >= 0.0


def test_api_verification_endpoints_preserve_omr_and_export_consistent_musicxml(
    work_dir: Path,
) -> None:
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))

    sc = _make_score(
        [[(60, 1.0), (72, 1.0), (64, 1.0), (65, 1.0)]],
    )
    # Pre-attach verification report with high-confidence octave issue
    vis_ev = {
        (1, 1): VisualSymbolEvidence(
            bar_number=1,
            note_index=1,
            score_type="jianpu",
            digit_box=VisualBBox(80.0, 40.0, 16.0, 22.0),
            octave_dots_below=1,
            confidence=0.92,
            source_method="ocr_symbol_box",
        )
    }
    pre_report = ScoreVerifier().verify(
        sc, precomputed_visual_evidence=vis_ev, base_octave=4
    )
    sc = _make_score(
        [[(60, 1.0), (72, 1.0), (64, 1.0), (65, 1.0)]],
        metadata={"verification_report": pre_report.to_dict()},
    )
    song = store.create_song("verify-api")
    omr_rev = store.add_revision(song["id"], sc, source="omr")

    get_resp = client.get(f"/api/v1/songs/{song['id']}/verification")
    assert get_resp.status_code == 200
    issues = get_resp.json()["report"]["issues"]
    oct_issue = next(it for it in issues if it["category"] == "octave")
    assert oct_issue["suggested_value"] == 48

    apply_resp = client.post(
        f"/api/v1/songs/{song['id']}/verification/apply",
        json={"decisions": {oct_issue["issue_id"]: 48}, "message": "fix octave"},
    )
    assert apply_resp.status_code == 200
    body = apply_resp.json()
    assert body["applied_count"] == 1
    assert body["revision"]["source"] == "manual"
    assert body["revision"]["parent_revision_id"] == omr_rev["id"]

    # Acceptance 5: Original OMR revision stays untouched
    omr_row = store.get_revision(omr_rev["id"])
    assert score_from_dict(json.loads(omr_row["score_json"])).notes[1].pitch == 72

    # Acceptance 6: Exported MusicXML reflects revised pitch (48 -> C3)
    xml_resp = client.get(f"/api/v1/songs/{song['id']}/score/musicxml?source=revision")
    assert xml_resp.status_code == 200
    assert "<octave>3</octave>" in xml_resp.text


def test_acceptance_criteria_1_to_7() -> None:
    # 1. Valid total beats but internal rhythm error is discovered
    bar_bad = [(60, 0.375), (62, 0.625), (64, 1.0), (65, 2.0)]
    res_bad = repair_bar_durations(
        [d for _, d in bar_bad], TimeSignature(4, 4), bar_beats=4.0
    )
    assert res_bad.internal_rhythm_error is True
    assert any(d.suspicious for d in res_bad.note_diagnostics)
    assert sum(res_bad.durations) == 4.0

    # 2. True high note (B5 = 83 with CV dot above) is NEVER lowered by an octave
    from backend.omr.rhythm_repair import NoteCVEvidence

    high_notes = [
        MusicNote(pitch=62, start_beat=0.0, duration=1.0),
        MusicNote(pitch=83, start_beat=1.0, duration=0.5),
        MusicNote(pitch=64, start_beat=1.5, duration=1.0),
    ]
    fixed_high, _cnt_high, _oct_recs = _fix_underlined_octave_jumps(
        high_notes,
        tonic_pc=0,
        base_octave=4,
        cv_by_note_idx={1: NoteCVEvidence(octave_dots_above=1, octave_dot_confidence=0.90)},
    )
    assert fixed_high[1].pitch == 83

    # 3. Octave error is classified separately from semitone errors
    ref = _make_score([[(60, 1.0), (64, 1.0), (67, 2.0)]])
    rec_oct = _make_score([[(72, 1.0), (64, 1.0), (67, 2.0)]])
    q = compare_scores(ref, rec_oct)
    assert len(q.octave_errors) == 1 and len(q.semitone_errors) == 0

    # 4. Triplets are protected and not normalized
    triplet_durs = [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0, 1.0, 2.0]
    rep_trip = repair_bar_durations(triplet_durs, TimeSignature(4, 4), bar_beats=4.0)
    assert abs(rep_trip.durations[0] - 1.0 / 3.0) < 1e-4

    # 7. Low-confidence octave jump (melodic leap only, no CV dot) refuses auto-override
    leap_notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=0.5),
        MusicNote(pitch=71, start_beat=0.5, duration=0.5),
        MusicNote(pitch=62, start_beat=1.0, duration=1.0),
    ]
    fixed_leap, _cnt_leap, leap_recs = _fix_underlined_octave_jumps(
        leap_notes, tonic_pc=0, base_octave=4
    )
    assert fixed_leap[1].pitch == 71
    assert leap_recs[0]["applied"] is False

    # 5 & 6. Non-destructive verification decision + MusicXML export consistency
    sc = _make_score([[(60, 1.0), (72, 1.0), (64, 2.0)]])
    rep = ScoreVerifier().verify(
        sc,
        precomputed_visual_evidence={
            (1, 1): VisualSymbolEvidence(
                bar_number=1,
                note_index=1,
                score_type="jianpu",
                octave_dots_below=1,
                confidence=0.90,
                source_method="ocr_symbol_box",
            )
        },
        base_octave=4,
    )
    oct_it = next(it for it in rep.issues if it.category is IssueCategory.OCTAVE)
    revised, _ = apply_verification_decisions(sc, rep.issues, selected_values={oct_it.issue_id: 48})
    assert sc.notes[1].pitch == 72
    assert revised.notes[1].pitch == 48
    exported = export_musicxml(revised, title="Acceptance")
    assert "<octave>3</octave>" in exported.xml


def test_post_recognition_secondary_and_live_jianpu_svg(work_dir: Path) -> None:
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))

    sc = _make_score([[(60, 1.0), (62, 1.0), (64, 1.0), (65, 1.0)]])
    song = store.create_song("live-jianpu-test")
    store.add_revision(song["id"], sc, source="omr")

    # 1. Post-recognition secondary verification (no issues -> 0 triggered bars)
    sec_resp = client.post(f"/api/v1/songs/{song['id']}/verification/secondary")
    assert sec_resp.status_code == 200
    sec_body = sec_resp.json()
    assert sec_body["song_id"] == song["id"]
    assert sec_body["secondary_stats"]["bars_checked"] == 0

    # 2. Live Dolce Jianpu SVG rendering with edited notes
    edited_notes = [
        {
            "pitch": 67,
            "start_beat": 0.0,
            "duration": 1.0,
            "velocity": 80,
            "voice": 0,
            "part_id": "P1",
            "staff_id": 1,
            "voice_id": 1,
            "tie": "none",
        },
        {
            "pitch": 69,
            "start_beat": 1.0,
            "duration": 1.0,
            "velocity": 80,
            "voice": 0,
            "part_id": "P1",
            "staff_id": 1,
            "voice_id": 1,
            "tie": "none",
        },
        {
            "pitch": 71,
            "start_beat": 2.0,
            "duration": 2.0,
            "velocity": 80,
            "voice": 0,
            "part_id": "P1",
            "staff_id": 1,
            "voice_id": 1,
            "tie": "none",
        },
    ]
    svg_resp = client.post(
        f"/api/v1/songs/{song['id']}/jianpu-svg",
        json={"notes": edited_notes},
    )
    assert svg_resp.status_code == 200
    svg_text = svg_resp.json()["svg"]
    assert "<svg" in svg_text and "</svg>" in svg_text

