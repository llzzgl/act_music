"""Tests for key transposition (3 sharps / 3 flats and semitone shifting)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.models.chord_event import ChordAnalysis, ChordCandidate, ChordEvent, ChordSource
from backend.models.song_score import (
    ArrangementConfig,
    Chord,
    KeySignatureEvent,
    Measure,
    MusicNote,
    SongScore,
    TempoMark,
    TimeSignature,
    with_measure_notes,
)
from backend.music.pipeline import build_score_from_analysis
from backend.music.transpose import (
    THREE_ACCIDENTAL_MAJOR_KEYS,
    resolve_transpose,
    transpose_chord_analysis,
    transpose_score,
)
from backend.services.chord_service import render_arrangement
from backend.storage.db import Store, connect


def _c_major_score() -> SongScore:
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=1.0, voice=0),
        MusicNote(pitch=64, start_beat=1.0, duration=1.0, voice=0),
        MusicNote(pitch=67, start_beat=2.0, duration=2.0, voice=0),
        MusicNote(pitch=67, start_beat=4.0, duration=1.0, voice=0),
        MusicNote(pitch=65, start_beat=5.0, duration=1.0, voice=0),
        MusicNote(pitch=64, start_beat=6.0, duration=1.0, voice=0),
        MusicNote(pitch=62, start_beat=7.0, duration=1.0, voice=0),
    )
    measures = with_measure_notes(
        (
            Measure(measure_number=1, start_beat=0.0, duration=4.0),
            Measure(measure_number=2, start_beat=4.0, duration=4.0),
        ),
        notes,
    )
    chords = (
        Chord(symbol="C", root_pc=0, quality="maj", start_beat=0.0, duration=4.0),
        Chord(symbol="G", root_pc=7, quality="maj", start_beat=4.0, duration=4.0),
    )
    return SongScore(
        song_id="test_c_major",
        title="Test C Major",
        key="C major",
        tempo=90.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(beat=0.0, bpm=90.0),),
        measures=measures,
        sections=(),
        chords=chords,
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", intro_bars=0, body_bars=2, outro_bars=0),
        notes=notes,
        key_signature_events=(KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0),),
        key_signature="C major",
        tonal_center="C major",
    )


def _c_major_analysis() -> ChordAnalysis:
    return ChordAnalysis(
        key_signature="C major",
        tonal_center="C major",
        events=(
            ChordEvent(
                root_pc=0,
                quality="maj",
                start_beat=0.0,
                duration=4.0,
                symbol="C",
                source=ChordSource.PRINTED,
                candidates=(
                    ChordCandidate(root_pc=0, quality="maj", score=1.0, symbol="C"),
                    ChordCandidate(root_pc=9, quality="min", score=0.6, symbol="Am"),
                ),
            ),
            ChordEvent(
                root_pc=7,
                quality="maj",
                start_beat=4.0,
                duration=4.0,
                bass_pc=11,
                inversion=1,
                symbol="G/B",
                source=ChordSource.PRINTED,
            ),
        ),
    )


def test_resolve_transpose_three_accidentals_from_c() -> None:
    expected = {
        "Eb major": (3, "Eb major", -3),
        "Bb major": (-2, "Bb major", -2),
        "F major": (5, "F major", -1),
        "C major": (0, "C major", 0),
        "G major": (-5, "G major", 1),
        "D major": (2, "D major", 2),
        "A major": (-3, "A major", 3),
    }
    assert len(THREE_ACCIDENTAL_MAJOR_KEYS) == 7
    for _fifths, key_name, _label in THREE_ACCIDENTAL_MAJOR_KEYS:
        semi, resolved_key, fifths = resolve_transpose("C major", target_key=key_name)
        assert (semi, resolved_key, fifths) == expected[key_name]


def test_transpose_score_and_analysis_to_eb_and_g() -> None:
    score = _c_major_score()
    analysis = _c_major_analysis()

    eb_score = transpose_score(score, 0, target_key="Eb major")
    eb_analysis = transpose_chord_analysis(analysis, 0, target_key="Eb major")
    assert eb_score.key == "Eb major"
    assert [n.pitch for n in eb_score.notes[:3]] == [63, 67, 70]
    assert [c.symbol for c in eb_score.chords] == ["Eb", "Bb"]
    assert eb_score.key_signature_events[0].fifths == -3
    assert [e.symbol for e in eb_analysis.events] == ["Eb", "Bb/D"]
    assert [c.symbol for c in eb_analysis.events[0].candidates] == ["Eb", "Cm"]

    g_score = transpose_score(score, 0, target_key="G major")
    g_analysis = transpose_chord_analysis(analysis, 0, target_key="G major")
    assert g_score.key == "G major"
    assert [n.pitch for n in g_score.notes[:3]] == [55, 59, 62]
    assert [e.symbol for e in g_analysis.events] == ["G", "D/F#"]

    arranged = build_score_from_analysis(
        eb_score,
        eb_analysis,
        pattern="texture",
        intro_bars=2,
        outro_bars=2,
    )
    assert arranged.key == "Eb major"
    assert arranged.key_signature_events[0].fifths == -3
    arranged.validate()


def test_render_arrangement_applies_transposition(tmp_path: Path) -> None:
    conn = connect(tmp_path / "test.sqlite3")
    store = Store(conn)
    song = store.create_song("Transposable Hymn")
    score = _c_major_score()
    store.add_revision(song["id"], score, source="omr")

    out = render_arrangement(
        store,
        song["id"],
        pattern="arpeggio",
        intro_bars=2,
        outro_bars=2,
        target_key="Bb major",
        render_audio=False,
        asset_root=tmp_path / "assets",
    )
    assert out["status"] == "ready"
    assert out["config"]["key"] == "Bb major"
    assert out["config"]["original_key"] == "C major"
    assert out["config"]["transpose_semitones"] == -2
    assert out["score"]["key"] == "Bb major"
    assert Path(out["midi_path"]).is_file()
    conn.close()


def test_resolve_transpose_rejects_mismatched_key_and_semitones() -> None:
    with pytest.raises(ValueError, match="does not match"):
        resolve_transpose("C major", target_key="G major", transpose_semitones=2)
