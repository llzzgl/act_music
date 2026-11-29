"""MusicXML -> SongScore -> accompaniment -> MIDI integration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.music.chord_analysis import analyze_chords
from backend.music.chord_editing import manual_edit
from backend.music.midi_generator import inspect_midi, write_midi
from backend.music.musicxml_parser import parse_musicxml
from backend.music.pipeline import (
    build_score_from_analysis,
    build_score_from_musicxml,
    generate_from_musicxml,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "musicxml"


def parsed(name: str):
    result = parse_musicxml(FIXTURES / name)
    assert result.errors == ()
    assert result.song_score is not None
    return result.song_score


def test_arrangement_wraps_the_parsed_body_in_intro_and_outro() -> None:
    score = build_score_from_musicxml(parsed("c_major_basic.musicxml"), pattern="arpeggio")

    assert score.arrangement.pattern == "arpeggio"
    assert score.total_bars == 10
    assert [(s.name, s.start_bar, s.end_bar) for s in score.sections] == [
        ("intro", 1, 4),
        ("body", 5, 6),
        ("outro", 7, 10),
    ]
    assert [chord.symbol for chord in score.chords] == [
        "F",
        "G",
        "C",
        "G",
        "C",
        "G",
        "F",
        "G",
        "C",
        "C",
    ]
    assert len(score.tracks) == 2
    assert score.tracks[0].name == "right_hand"
    assert score.tracks[1].name == "left_hand"
    assert all(0.0 <= note.start_beat < score.total_beats for note in score.notes)


def test_parsed_tempo_is_kept_and_tempo_changes_are_shifted_after_the_intro() -> None:
    score = build_score_from_musicxml(parsed("tempo_changes.musicxml"), pattern="block")

    assert [(mark.beat, mark.bpm) for mark in score.tempo_map] == [
        (0.0, 120.0),
        (20.0, 60.0),
    ]
    assert score.tempo == 120.0


def test_minor_key_is_arranged_in_minor_mode() -> None:
    score = parsed("a_minor.musicxml")

    built = build_score_from_musicxml(score)

    assert built.total_bars == 10
    assert built.key == score.key
    assert built.key_signature_events[0].mode == "minor"
    assert built.metadata["analysis_mode"] == "natural_minor"
    body = [chord.symbol for chord in built.chords[4:6]]
    assert body == ["Am", "Em"]
    # A minor song must resolve its song-derived outro to A minor, not A major.
    assert built.chords[-1].symbol == "Am"


def test_pickup_measures_are_preserved() -> None:
    built = build_score_from_musicxml(parsed("pickup.musicxml"), pattern="block")

    assert built.total_bars == 10
    assert [measure.duration for measure in built.measures] == [1.0, 4.0] * 5
    assert built.measures[0].duration == 1.0
    assert built.measures[1].start_beat == 1.0


def test_body_repeats_and_song_derived_sections() -> None:
    source = parsed("c_major_basic.musicxml")
    analysis = analyze_chords(source)

    built = build_score_from_analysis(
        source,
        analysis,
        pattern="arpeggio",
        intro_bars=4,
        outro_bars=4,
        body_repeats=2,
        song_sections=True,
    )

    assert built.total_bars == 4 + 2 * len(source.measures) + 4
    assert [(s.name, s.start_bar, s.end_bar) for s in built.sections] == [
        ("intro", 1, 4),
        ("body", 5, 6),
        ("body_2", 7, 8),
        ("outro", 9, 12),
    ]
    # Repeating the body also repeats its chord windows.
    body_symbols = [c.symbol for c in built.chords[4:6]]
    assert [c.symbol for c in built.chords[6:8]] == body_symbols
    assert built.chords[-1].symbol in ("C", "Cmaj")
    assert built.metadata["body_repeats"] == 2
    assert built.metadata["song_sections"] is True


def test_texture_pattern_keeps_melody_and_phrase_plan() -> None:
    source = parsed("c_major_basic.musicxml")
    analysis = analyze_chords(source)

    built = build_score_from_analysis(
        source,
        analysis,
        pattern="texture",
        intro_bars=4,
        outro_bars=4,
    )

    assert built.arrangement.pattern == "texture"
    assert built.total_bars == 10
    assert [track.name for track in built.tracks] == ["right_hand", "left_hand"]
    assert len(built.tracks[0].notes) == len(source.notes)
    assert built.metadata["texture"]["melody_notes"] == len(source.notes)
    assert built.metadata["texture"]["accompaniment_notes"] > 0
    assert built.metadata["texture"]["legato_notes"] >= 0
    # The guide melody starts at the first body bar after the intro.
    assert any(
        note.pitch == source.notes[0].pitch
        and abs(note.start_beat - (4 * built.bar_beats)) < 1e-6
        for note in built.tracks[0].notes
    )
    assert built.validate() is None


def test_manually_edited_chords_drive_the_arrangement() -> None:
    chords_dir = Path(__file__).resolve().parent / "fixtures" / "chords" / "major"
    parsed_result = parse_musicxml(chords_dir / "c_major_progression.musicxml")
    assert parsed_result.song_score is not None
    source = parsed_result.song_score

    analysis = analyze_chords(source)
    edited = manual_edit(analysis, 0, root_pc=9, quality="min")

    built = build_score_from_analysis(source, edited, pattern="bass_chord")

    assert built.chords[4].symbol == "Am"
    assert built.metadata["chord_digest"] == edited.digest
    assert built.metadata["chord_digest"] != analysis.digest


def test_generate_from_musicxml_writes_a_midi_file(work_dir: Path) -> None:
    build = generate_from_musicxml(
        FIXTURES / "c_major_basic.musicxml",
        pattern="bass_chord",
        render=False,
        midi_dir=work_dir,
        wav_dir=work_dir,
    )

    assert Path(build.midi_path).is_file()
    assert build.wav_path is None

    info = inspect_midi(build.midi_path)
    assert info["track_count"] == 2
    assert info["note_count"] == len(build.score.notes)
    assert info["tempo_bpm"] == 120.0
    assert info["instruments"][0]["name"] == "right_hand"


def test_midi_contains_the_shifted_tempo_change(work_dir: Path) -> None:
    score = build_score_from_musicxml(parsed("tempo_changes.musicxml"), pattern="block")
    midi_path = work_dir / "tempo.mid"

    write_midi(score, midi_path)

    info = inspect_midi(midi_path)
    assert [round(item["time"], 3) for item in info["tempo_changes"]] == [0.0, 10.0]
    assert [item["bpm"] for item in info["tempo_changes"]] == [120.0, 60.0]


def test_body_repeats_copy_tempo_events() -> None:
    score = build_score_from_musicxml(
        parsed("tempo_changes.musicxml"), pattern="block", body_repeats=2
    )

    assert [(mark.beat, mark.bpm) for mark in score.tempo_map] == [
        (0.0, 120.0),
        (20.0, 60.0),
        (24.0, 120.0),
        (28.0, 60.0),
    ]
    assert score.total_beats == 48.0
    assert score.duration_seconds == pytest.approx(36.0)


def test_multiple_time_signatures_are_preserved() -> None:
    source = parsed("meter_changes.musicxml")
    built = build_score_from_musicxml(
        source, pattern="block", intro_bars=1, outro_bars=1, body_repeats=2
    )

    assert [measure.duration for measure in built.measures] == [4.0, 4.0, 3.0, 4.0, 3.0, 3.0]
    assert [measure.measure_number for measure in built.measures] == list(range(1, 7))
    assert built.measures[2].time_signature.numerator == 3
    assert built.measures[3].time_signature.numerator == 4
    assert [(event.beat, event.time_signature.numerator) for event in built.time_signature_events] == [
        (0.0, 4),
        (4.0, 4),
        (8.0, 3),
        (11.0, 4),
        (15.0, 3),
        (18.0, 3),
    ]
    timeline = built.timeline()
    assert [bar.duration for bar in timeline.bars] == [4.0, 4.0, 3.0, 4.0, 3.0, 3.0]
    assert timeline.total_beats == built.total_beats


def test_texture_motif_quotes_source_in_intro_and_outro() -> None:
    source = parsed("c_major_basic.musicxml")
    analysis = analyze_chords(source)

    built = build_score_from_analysis(
        source,
        analysis,
        pattern="texture",
        intro_bars=2,
        outro_bars=2,
        motif_sections=True,
    )

    assert built.total_bars == 6
    texture = built.metadata["texture"]
    assert texture["motif_notes"] == 16
    assert texture["melody_notes"] == len(source.notes) + 16
    # The intro quotes the first source pitch, and the outro resolves to tonic.
    assert any(note.pitch == source.notes[0].pitch and abs(note.start_beat) < 1e-6 for note in built.notes)
    last = max(built.notes, key=lambda note: (note.start_beat, note.pitch))
    assert last.pitch % 12 == 0
    assert built.validate() is None


def test_global_density_thins_low_density_accompaniment() -> None:
    source = parsed("c_major_basic.musicxml")
    analysis = analyze_chords(source)

    full = build_score_from_analysis(
        source, analysis, pattern="arpeggio", intro_bars=2, outro_bars=2
    )
    sparse = build_score_from_analysis(
        source,
        analysis,
        pattern="arpeggio",
        intro_bars=2,
        outro_bars=2,
        global_density=True,
    )

    assert sparse.metadata["global_density"] is True
    assert len(sparse.notes) < len(full.notes)
    assert sparse.validate() is None


def test_interlude_bars_are_inserted_before_the_outro() -> None:
    source = parsed("c_major_basic.musicxml")
    score = build_score_from_musicxml(
        source,
        pattern="arpeggio",
        intro_bars=2,
        interlude_bars=2,
        outro_bars=2,
        body_repeats=1,
    )

    assert [section.name for section in score.sections] == [
        "intro",
        "body",
        "interlude",
        "outro",
    ]
    assert score.sections[2].start_bar == 5
    assert score.sections[2].end_bar == 6
    assert score.arrangement.interlude_bars == 2
    assert any(
        score.sections[2].start_bar <= measure.measure_number <= score.sections[2].end_bar
        for measure in score.measures
    )
    assert score.validate() is None


def test_texture_supports_an_instrumental_interlude() -> None:
    source = parsed("c_major_basic.musicxml")
    score = build_score_from_musicxml(
        source,
        pattern="texture",
        intro_bars=1,
        interlude_bars=1,
        outro_bars=1,
        body_repeats=1,
    )

    assert [section.name for section in score.sections] == [
        "intro",
        "body",
        "interlude",
        "outro",
    ]
    assert score.arrangement.interlude_bars == 1
    assert score.metadata["texture"]["interlude_source"] is not None
    assert score.validate() is None


def test_texture_supports_pickup_and_meter_changes() -> None:
    source = parsed("pickup.musicxml")
    score = build_score_from_musicxml(
        source,
        pattern="texture",
        intro_bars=0,
        outro_bars=0,
        body_repeats=1,
        melody_mode="throughout",
    )

    assert [measure.duration for measure in source.measures] != [
        source.time_signature.bar_beats
    ] * len(source.measures)
    assert [measure.duration for measure in score.measures] == [
        measure.duration for measure in source.measures
    ]
    assert score.validate() is None
