"""Tests for the Musical Transition Engine, Bridge Generator, and API."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models.song_score import (
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
    Chord,
    Hand,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TieState,
    TimeSignature,
    TimeSignatureEvent,
    Track,
    with_measure_notes,
)
from backend.models.transition import LyricAlignment
from backend.music.bridge_generator import generate_bridge
from backend.music.transition_engine import (
    analyze_target_entry,
    detect_source_phrase_end,
    extract_melody_notes,
    plan_transition,
)
from backend.storage.db import Store, connect


def _build_test_score(*, tied_melody: bool = False, mixed_meter: bool = False) -> SongScore:
    ts1 = TimeSignature(4, 4)
    ts2 = TimeSignature(3, 4) if mixed_meter else ts1
    m1 = Measure(1, 0.0, 4.0, time_signature=ts1)
    m2 = Measure(2, 4.0, ts2.bar_beats, time_signature=ts2)
    m3 = Measure(3, 4.0 + ts2.bar_beats, 4.0, time_signature=ts1)
    m4 = Measure(4, 8.0 + ts2.bar_beats, 4.0, time_signature=ts1)

    notes: list[MusicNote] = [
        MusicNote(60, 0.0, 2.0, velocity=90, voice=VOICE_RIGHT, role="melody"),
        MusicNote(64, 2.0, 2.0, velocity=90, voice=VOICE_RIGHT, role="melody"),
        # Left hand loud accompaniment that must NOT be mistaken for melody
        MusicNote(48, 0.0, 3.8, velocity=110, voice=VOICE_LEFT, role="accompaniment"),
        MusicNote(43, 4.0, 3.8, velocity=115, voice=VOICE_LEFT, role="accompaniment"),
    ]
    if tied_melody:
        notes.extend(
            [
                MusicNote(
                    67,
                    4.0,
                    2.0,
                    velocity=88,
                    voice=VOICE_RIGHT,
                    tie=TieState.START,
                    role="melody",
                ),
                MusicNote(
                    67,
                    6.0,
                    1.5,
                    velocity=88,
                    voice=VOICE_RIGHT,
                    tie=TieState.STOP,
                    role="melody",
                ),
            ]
        )
    else:
        notes.append(MusicNote(67, 4.0, 1.5, velocity=88, voice=VOICE_RIGHT, role="melody"))

    # Target segment in bar 3 starts with a 2-beat pickup
    target_bar_start = m3.start_beat
    notes.append(
        MusicNote(
            72,
            target_bar_start + 2.0,
            2.0,
            velocity=92,
            voice=VOICE_RIGHT,
            role="melody",
        )
    )
    notes.append(
        MusicNote(
            74,
            m4.start_beat,
            4.0,
            velocity=92,
            voice=VOICE_RIGHT,
            role="melody",
        )
    )

    measures = with_measure_notes((m1, m2, m3, m4), notes)
    rh = tuple(sorted((n for n in notes if n.voice == VOICE_RIGHT), key=lambda n: (n.start_beat, n.pitch)))
    lh = tuple(sorted((n for n in notes if n.voice == VOICE_LEFT), key=lambda n: (n.start_beat, n.pitch)))
    chords = (
        Chord("C", 0, "maj", 0.0, 4.0),
        Chord("G", 7, "maj", 4.0, ts2.bar_beats),
        Chord("Am", 9, "min", m3.start_beat, 4.0),
        Chord("F", 5, "maj", m4.start_beat, 4.0),
    )
    ts_events = (
        (TimeSignatureEvent(0.0, ts1), TimeSignatureEvent(4.0, ts2))
        if mixed_meter
        else (TimeSignatureEvent(0.0, ts1),)
    )
    return SongScore(
        song_id="trans-test",
        title="Transition Test",
        key="C major",
        tempo=120.0,
        time_signature=ts1,
        tempo_map=(TempoMark(0.0, 120.0), TempoMark(4.0, 90.0)),
        measures=measures,
        sections=(Section("body", 1, 4),),
        chords=chords,
        tracks=(
            Track(0, "right_hand", 0, Hand.RIGHT, rh),
            Track(1, "left_hand", 0, Hand.LEFT, lh),
        ),
        arrangement=ArrangementConfig(pattern="none", body_bars=4),
        notes=tuple(sorted(notes, key=lambda n: (n.start_beat, n.pitch))),
        time_signature_events=ts_events,
    )


def test_extract_melody_ignores_loud_left_hand_and_merges_ties() -> None:
    score = _build_test_score(tied_melody=True)
    melody = extract_melody_notes(score)
    assert all(n.voice == VOICE_RIGHT for n in melody)
    tied = [n for n in melody if n.pitch == 67]
    assert len(tied) == 1
    assert tied[0].start_beat == pytest.approx(4.0)
    assert tied[0].end_beat == pytest.approx(7.5)


def test_source_phrase_end_priority_and_degradation() -> None:
    score = _build_test_score(tied_melody=True)
    alignments = (
        LyricAlignment("lyr-1", "微", 4.0, 5.5, note_ids=("n1",), confidence=0.98),
        LyricAlignment("lyr-2", "笑。", 5.5, 7.5, note_ids=("n2",), confidence=0.97),
    )
    end_with_lyric = detect_source_phrase_end(score, 4.5, lyric_alignments=alignments)
    assert end_with_lyric.source_priority == "lyric_alignment"
    assert end_with_lyric.end_beat == pytest.approx(7.5)
    assert end_with_lyric.degraded_reason is None

    end_fallback = detect_source_phrase_end(score, 4.5)
    assert end_fallback.source_priority != "lyric_alignment"
    assert end_fallback.degraded_reason is not None


def test_target_entry_pickup_and_same_bar_vs_next_bar_planning() -> None:
    score = _build_test_score()
    seg = {"name": "副歌", "start_bar": 3, "end_bar": 4, "start_offset_beats": 2.0}
    entry = analyze_target_entry(score, seg)
    assert entry.pickup_offset_beats == pytest.approx(2.0)
    assert entry.vocal_entry_beat == pytest.approx(10.0)
    assert entry.downbeat_beat == pytest.approx(12.0)

    # Requested at beat 4.2 in bar 2: melody ends at 5.5, pickup=2.0 fits at 4.0+2.0=6.0 in same bar!
    plan_same = plan_transition(
        score,
        request_id="req-same",
        source_segment_id="verse",
        target_segment=seg,
        requested_at_beat=4.2,
        strategy="immediate",
    )
    assert plan_same.source_stop_beat == pytest.approx(6.0)

    # Requested at beat 7.0 in bar 2: 6.0 already passed, must advance to bar 3 + 2.0 = 10.0
    plan_next = plan_transition(
        score,
        request_id="req-next",
        source_segment_id="verse",
        target_segment=seg,
        requested_at_beat=7.0,
        strategy="immediate",
    )
    assert plan_next.source_stop_beat == pytest.approx(10.0)


@pytest.mark.parametrize("length_choice", ["1", "2", "4", "auto"])
def test_bridge_generator_produces_valid_piano_only_score(length_choice: str) -> None:
    score = _build_test_score()
    seg = {"name": "副歌", "start_bar": 3, "end_bar": 4, "start_offset_beats": 2.0}
    entry = analyze_target_entry(score, seg)
    generated = generate_bridge(
        score,
        bridge_plan_id=f"br-{length_choice}",
        source_beat=4.0,
        target_entry=entry,
        cadence_type="PAC",
        length_choice=length_choice,  # type: ignore[arg-type]
    )
    generated.score.validate()
    expected_bars = 2 if length_choice == "auto" else int(length_choice)
    assert generated.plan.bars == expected_bars
    assert all(n.role == "interlude" for n in generated.score.all_notes)


def test_transition_plan_api_endpoint(tmp_path: Path) -> None:
    store = Store(connect(tmp_path / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    song = store.create_song("transition-api")
    store.add_revision(song["id"], _build_test_score(), source="omr")

    resp = client.post(
        f"/api/v1/songs/{song['id']}/transition-plan",
        json={
            "request_id": "req-api-1",
            "source_segment_id": "verse",
            "target_segment": {
                "name": "副歌",
                "start_bar": 3,
                "end_bar": 4,
                "start_offset_beats": 2.0,
                "transition_bars": 0,
            },
            "requested_at_beat": 4.5,
            "strategy": "phrase_end",
            "bridge_choice": "2",
            "intro_offset_beats": 0.0,
            "render_bridge": False,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["plan"]["bridge_enabled"] is True
    assert data["plan"]["bridge_bars"] == 2
    assert len(data["bridge_notes"]) > 0


def test_auto_pickup_analysis_and_soundfont_endpoints(tmp_path: Path) -> None:
    from backend.audio.audio_renderer import list_soundfonts
    from backend.music.phrase_analysis import analyze_bar_pickup, build_arrangement_plan

    score = _build_test_score()
    pickup_beats, offset_beats = analyze_bar_pickup(score, 3)
    assert offset_beats == pytest.approx(2.0)
    assert pickup_beats == pytest.approx(2.0)

    plan = build_arrangement_plan(score, phrase_bars=2)
    assert len(plan.phrases) >= 2
    assert plan.phrases[1].start_offset_beats == pytest.approx(2.0)
    assert plan.phrases[1].pickup_beats == pytest.approx(2.0)

    sfs = list_soundfonts()
    assert any(item["format"] == "sf2" for item in sfs)

    store = Store(connect(tmp_path / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    song = store.create_song("pickup-api")
    store.add_revision(song["id"], score, source="omr")

    sf_resp = client.get("/api/v1/soundfonts")
    assert sf_resp.status_code == 200
    assert len(sf_resp.json()) >= 1

    pk_resp = client.get(f"/api/v1/songs/{song['id']}/pickup?start_bar=3")
    assert pk_resp.status_code == 200
    assert pk_resp.json()["pickup_beats"] == pytest.approx(2.0)
    assert pk_resp.json()["start_offset_beats"] == pytest.approx(2.0)


def test_guide_mode_aligns_to_true_phrase_head_with_pickup() -> None:
    from backend.music.chord_analysis import analyze_chords
    from backend.music.texture_arranger import arrange_texture

    ts = TimeSignature(4, 4)
    bars = tuple(Measure(i, (i - 1) * 4.0, 4.0, time_signature=ts) for i in range(1, 5))
    # Bar 1: beat 0..2 phrase 1; Bar 2: beat 4..6 phrase 1 end, beat 7..8 pickup of segment 2!
    notes = [
        MusicNote(60, 0.0, 2.0, velocity=90, voice=VOICE_RIGHT),
        MusicNote(62, 4.0, 2.0, velocity=90, voice=VOICE_RIGHT),  # end of phrase 1 in bar 2
        MusicNote(67, 7.0, 1.0, velocity=92, voice=VOICE_RIGHT),  # pickup of segment 2 at bar 2 + 3.0
        MusicNote(72, 8.0, 2.0, velocity=92, voice=VOICE_RIGHT),  # downbeat of segment 2 in bar 3
        MusicNote(74, 12.0, 2.0, velocity=90, voice=VOICE_RIGHT),
    ]
    score = SongScore(
        song_id="guide-head-test",
        title="Guide Head",
        key="C major",
        tempo=100.0,
        time_signature=ts,
        tempo_map=(TempoMark(0.0, 100.0),),
        measures=with_measure_notes(bars, notes),
        sections=(Section("body", 1, 4),),
        chords=(),
        tracks=(Track(0, "rh", 0, Hand.RIGHT, tuple(notes)),),
        arrangement=ArrangementConfig(pattern="texture", body_bars=4),
        notes=tuple(notes),
    )
    analysis = analyze_chords(score)
    arranged = arrange_texture(
        score,
        analysis,
        analysis.to_chords(),
        intro_bars=0,
        body_bars=4,
        outro_bars=0,
        body_repeats=1,
        bar_beats=4.0,
        melody_mode="guide",
        segments=[{"name": "副歌", "start_bar": 2, "end_bar": 4, "start_offset_beats": 3.0}],
    )
    guide_starts = [round(n.start_beat, 2) for n in arranged.melody]
    # Must NOT play beat 4.0 (end of phrase 1 in bar 2); must guide at beat 7.0 (segment pickup) and beat 8.0!
    assert 4.0 not in guide_starts
    assert 7.0 in guide_starts
    assert 8.0 in guide_starts
