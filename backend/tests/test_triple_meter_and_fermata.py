"""Tests for 3/4 triple-meter accompaniment and fermata extra-bar expansion."""

from __future__ import annotations

from pathlib import Path

from backend.models.chord_event import ChordAnalysis, ChordEvent, ChordSource
from backend.models.song_score import (
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
    Chord,
    KeySignatureEvent,
    Measure,
    MusicNote,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
    with_measure_notes,
)
from backend.music.musicxml_export import export_musicxml
from backend.music.musicxml_parser import parse_musicxml
from backend.music.piano_arranger import arrange_chord
from backend.music.pipeline import build_score_from_analysis
from backend.storage.score_codec import score_from_dict, score_to_dict


def _sample_chord_34(start_beat: float = 0.0) -> Chord:
    return Chord(
        symbol="C",
        root_pc=0,
        quality="maj",
        start_beat=start_beat,
        duration=3.0,
    )


def _sample_score(
    *,
    ts: TimeSignature,
    fermata_bar: int | None = None,
    total_bars: int = 4,
) -> tuple[SongScore, ChordAnalysis]:
    bar_beats = ts.bar_beats
    notes: list[MusicNote] = []
    measures: list[Measure] = []
    events: list[ChordEvent] = []

    for bar_idx in range(1, total_bars + 1):
        start = (bar_idx - 1) * bar_beats
        measures.append(
            Measure(
                measure_number=bar_idx,
                start_beat=start,
                duration=bar_beats,
                time_signature=ts,
            )
        )
        notes.append(
            MusicNote(
                pitch=60 + (bar_idx % 5),
                start_beat=start,
                duration=bar_beats,
                velocity=84,
                voice=VOICE_RIGHT,
                fermata=(bar_idx == fermata_bar),
            )
        )
        events.append(
            ChordEvent(
                root_pc=0 if bar_idx % 2 == 1 else 7,
                quality="maj",
                start_beat=start,
                duration=bar_beats,
                symbol="C" if bar_idx % 2 == 1 else "G",
                source=ChordSource.INFERRED,
            )
        )

    bound_measures = with_measure_notes(measures, notes)
    score = SongScore(
        song_id="test-triple-fermata",
        title="Test Triple & Fermata",
        key="C major",
        tempo=90.0,
        time_signature=ts,
        tempo_map=(TempoMark(beat=0.0, bpm=90.0),),
        measures=bound_measures,
        sections=(),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", intro_bars=0, body_bars=total_bars, outro_bars=0),
        notes=tuple(notes),
        key_signature_events=(KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0),),
        time_signature_events=(TimeSignatureEvent(beat=0.0, time_signature=ts),),
    )
    score.validate()
    analysis = ChordAnalysis(
        key_signature="C major",
        tonal_center="C major",
        events=tuple(events),
    )
    return score, analysis


def test_34_block_arpeggio_bass_chord_align_to_triple_beats() -> None:
    chord = _sample_chord_34()

    block_notes = arrange_chord(
        chord,
        ArrangementConfig(pattern="block"),
        density=1.5,
        is_triple_34=True,
    )
    rh_block_starts = sorted({round(n.start_beat, 4) for n in block_notes if n.voice == VOICE_RIGHT})
    assert rh_block_starts == [0.0, 1.0, 2.0]

    arp_notes = arrange_chord(
        chord,
        ArrangementConfig(pattern="arpeggio"),
        density=1.5,
        is_triple_34=True,
    )
    rh_arp_starts = [round(n.start_beat, 4) for n in arp_notes if n.voice == VOICE_RIGHT]
    assert rh_arp_starts == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]

    bc_notes = arrange_chord(
        chord,
        ArrangementConfig(pattern="bass_chord"),
        density=1.5,
        is_triple_34=True,
    )
    lh_bc_starts = sorted({round(n.start_beat, 4) for n in bc_notes if n.voice == VOICE_LEFT})
    rh_bc_starts = sorted({round(n.start_beat, 4) for n in bc_notes if n.voice == VOICE_RIGHT})
    assert lh_bc_starts == [0.0]
    assert rh_bc_starts == [1.0, 2.0]


def test_34_texture_avoids_duple_split_offsets() -> None:
    score, analysis = _sample_score(ts=TimeSignature(3, 4), total_bars=4)
    arranged = build_score_from_analysis(
        score,
        analysis,
        pattern="texture",
        intro_bars=0,
        outro_bars=0,
        body_repeats=1,
    )
    arranged.validate()

    lh_notes = [n for n in arranged.notes if n.voice == VOICE_LEFT]
    offsets_in_bar = {round(n.start_beat % 3.0, 4) for n in lh_notes}
    assert 0.75 not in offsets_in_bar
    assert 1.5 not in offsets_in_bar or 0.5 in offsets_in_bar
    assert offsets_in_bar.issubset({0.0, 0.5, 1.0, 1.5, 2.0, 2.5})


def test_fermata_roundtrips_in_codec_and_musicxml(tmp_path: Path) -> None:
    score, _ = _sample_score(ts=TimeSignature(6, 8), fermata_bar=2, total_bars=3)

    payload = score_to_dict(score)
    restored = score_from_dict(payload)
    assert [n.fermata for n in restored.notes] == [False, True, False]

    xml_path = tmp_path / "fermata.musicxml"
    xml_path.write_text(export_musicxml(score).xml, encoding="utf-8")
    parsed = parse_musicxml(xml_path)
    assert parsed.song_score is not None
    assert [n.fermata for n in parsed.song_score.notes] == [False, True, False]


def test_fermata_expands_by_extra_full_measure_and_shifts_timeline() -> None:
    score, analysis = _sample_score(ts=TimeSignature(6, 8), fermata_bar=2, total_bars=3)
    arranged = build_score_from_analysis(
        score,
        analysis,
        pattern="texture",
        intro_bars=0,
        outro_bars=0,
        body_repeats=1,
    )
    arranged.validate()

    # Original 3 bars (3.0 beats each = 9.0) + 1 extra bar (3.0 beats) = 4 bars / 12.0 beats.
    assert arranged.total_bars == 4
    assert arranged.total_beats == 12.0

    melody = sorted(
        (n for n in arranged.notes if n.voice == VOICE_RIGHT and n.role == "melody"),
        key=lambda n: n.start_beat,
    )
    assert len(melody) == 3
    # Bar 1 note: beat 0, dur ~3.0 (+0.04 legato overlap)
    assert abs(melody[0].start_beat - 0.0) < 1e-6
    # Bar 2 fermata note: beat 3.0, extended from 3.0 to 6.0 (+0.04 legato overlap)
    assert abs(melody[1].start_beat - 3.0) < 1e-6
    assert abs(melody[1].duration - 6.04) < 1e-3
    # Bar 3 note shifted from beat 6.0 -> beat 9.0
    assert abs(melody[2].start_beat - 9.0) < 1e-6
    assert arranged.metadata["fermata_expanded_bars"] == [2]
