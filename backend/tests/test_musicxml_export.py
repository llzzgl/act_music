"""SongScore -> MusicXML exporter: round trips, edge cases and the HTTP route."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models.song_score import (
    ArrangementConfig,
    KeySignatureEvent,
    Measure,
    MusicNote,
    Part,
    SongScore,
    TempoMark,
    TieState,
    TimeSignature,
    TimeSignatureEvent,
    with_measure_notes,
)
from backend.music.musicxml_export import (
    MUSICXML_MEDIA_TYPE,
    export_musicxml,
    write_musicxml,
)
from backend.music.musicxml_parser import parse_musicxml
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml"

FIXTURE_NAMES = [
    "a_minor",
    "accidentals",
    "c_major_basic",
    "c_over_e",
    "grand_staff",
    "pickup",
    "rests_dotted",
    "tempo_changes",
    "tie_across_bar",
    "time_3_4",
    "time_6_8",
    "triplets",
]


# ----------------------------------------------------------------- helpers
def _build_score(
    notes: tuple[MusicNote, ...],
    *,
    bars: int = 2,
    bar_beats: float = 4.0,
    parts: tuple[Part, ...] | None = None,
    key_events: tuple[KeySignatureEvent, ...] | None = None,
    tempo_map: tuple[TempoMark, ...] | None = None,
) -> SongScore:
    measures = tuple(
        Measure(measure_number=index + 1, start_beat=index * bar_beats, duration=bar_beats)
        for index in range(bars)
    )
    measures = with_measure_notes(measures, notes)
    score = SongScore(
        song_id="test-song",
        title="Export test",
        key="C major",
        tempo=120.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=tempo_map or (TempoMark(0.0, 120.0),),
        measures=measures,
        sections=(),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="block"),
        notes=notes,
        rests=(),
        parts=parts if parts is not None else (Part(part_id="P1", name="Piano", staff_ids=(1,)),),
        key_signature_events=key_events
        or (KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0),),
        time_signature_events=(TimeSignatureEvent(0.0, TimeSignature(4, 4)),),
    )
    score.validate()
    return score


def _round_trip(score: SongScore, work_dir: Path, name: str = "round-trip"):
    result = export_musicxml(score)
    path = work_dir / f"{name}.musicxml"
    path.write_text(result.xml, encoding="utf-8")
    parsed = parse_musicxml(path)
    assert parsed.errors == (), parsed.errors
    assert parsed.song_score is not None
    return result, parsed.song_score


def _performance(score: SongScore) -> list[tuple[int, float, float, int]]:
    return sorted(
        (note.pitch, round(note.start_beat, 6), round(note.duration, 6), note.staff_id)
        for note in score.performance_notes()
    )


# ------------------------------------------------------------- round trips
@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_fixture_round_trip_preserves_music(name: str, work_dir: Path) -> None:
    original = parse_musicxml(FIXTURES / f"{name}.musicxml").song_score
    assert original is not None

    _result, reparsed = _round_trip(original, work_dir, name)

    assert _performance(reparsed) == _performance(original)
    assert [(m.start_beat, m.duration) for m in reparsed.measures] == [
        (m.start_beat, m.duration) for m in original.measures
    ]
    assert reparsed.parts == original.parts
    assert reparsed.key_signature_events == original.key_signature_events
    assert reparsed.time_signature_events == original.time_signature_events
    assert reparsed.tempo_map == original.tempo_map
    assert sorted(
        (n.pitch, n.start_beat, n.duration, n.staff_id, n.tie)
        for n in reparsed.all_notes
    ) == sorted(
        (n.pitch, n.start_beat, n.duration, n.staff_id, n.tie)
        for n in original.all_notes
    )


def test_cross_bar_note_is_split_into_a_tie_chain(work_dir: Path) -> None:
    note = MusicNote(pitch=60, start_beat=2.0, duration=6.0)
    score = _build_score((note,))

    result, reparsed = _round_trip(score, work_dir, "cross-bar")

    ties = [n.tie for n in reparsed.all_notes]
    assert ties == [TieState.START, TieState.STOP]
    assert _performance(reparsed) == [(60, 2.0, 6.0, 1)]
    assert result.warnings


@pytest.mark.parametrize("duration", [0.75, 1.25, 1.5, 2.5, 3.25])
def test_complex_durations_are_split_into_tied_notes(duration: float, work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=duration),))

    _result, reparsed = _round_trip(score, work_dir, f"duration-{duration}")

    assert _performance(reparsed) == [(60, 0.0, duration, 1)]


def test_two_voices_on_one_staff_keep_their_voice_numbers(work_dir: Path) -> None:
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=4.0, voice_id=1),
        MusicNote(pitch=64, start_beat=0.0, duration=4.0, voice_id=2),
    )
    score = _build_score(notes)

    _result, reparsed = _round_trip(score, work_dir, "two-voices")

    assert sorted((n.pitch, n.voice_id) for n in reparsed.all_notes) == [(60, 1), (64, 2)]


def test_overlapping_notes_in_one_voice_get_a_separate_voice(work_dir: Path) -> None:
    notes = (
        MusicNote(pitch=60, start_beat=0.0, duration=3.0, voice_id=1),
        MusicNote(pitch=62, start_beat=1.0, duration=1.0, voice_id=1),
    )
    score = _build_score(notes)

    result, reparsed = _round_trip(score, work_dir, "overlap")

    assert any("overlapping notes" in warning for warning in result.warnings)
    assert _performance(reparsed) == _performance(score)
    assert {n.voice_id for n in reparsed.all_notes} == {1, 2}


def test_mid_measure_key_change_moves_to_the_next_bar(work_dir: Path) -> None:
    notes = tuple(
        MusicNote(pitch=pitch, start_beat=float(beat), duration=1.0)
        for beat, pitch in enumerate((60, 62, 64, 65, 67))
    )
    score = _build_score(
        notes,
        key_events=(
            KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0),
            KeySignatureEvent(beat=2.0, tonic=7, mode="major", fifths=1),
        ),
    )

    result, reparsed = _round_trip(score, work_dir, "mid-key")

    assert any("next bar line" in warning for warning in result.warnings)
    assert [event.beat for event in reparsed.key_signature_events] == [0.0, 4.0]


def test_grand_staff_export_merges_into_one_part_with_two_staves(work_dir: Path) -> None:
    original = parse_musicxml(FIXTURES / "grand_staff.musicxml").song_score
    assert original is not None

    result, reparsed = _round_trip(original, work_dir, "grand")

    assert result.part_count == 1
    assert "<staves>2</staves>" in result.xml
    assert "<staff>2</staff>" in result.xml
    assert "<backup>" in result.xml
    assert reparsed.parts == original.parts
    assert len(reparsed.parts) == 1 and reparsed.parts[0].staff_ids == (1, 2)


def test_missing_parts_are_derived_with_a_warning(work_dir: Path) -> None:
    note = MusicNote(pitch=60, start_beat=0.0, duration=4.0)
    score = _build_score((note,), parts=())

    result, reparsed = _round_trip(score, work_dir, "derived-part")

    assert any("derived" in warning for warning in result.warnings)
    # music21 normalises a single-staff part id to its <part-name> on import;
    # the structure (one piano staff) is what must survive.
    assert [part.staff_ids for part in reparsed.parts] == [(1,)]
    assert reparsed.parts[0].name == "Piano"


def test_empty_score_is_rejected() -> None:
    score = SongScore(
        song_id="empty",
        title="Empty",
        key="C major",
        tempo=120.0,
        time_signature=TimeSignature(4, 4),
        tempo_map=(TempoMark(0.0, 120.0),),
        measures=(),
        sections=(),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="block"),
    )
    with pytest.raises(ValueError, match="without measures"):
        export_musicxml(score)


def test_export_is_deterministic_and_declares_musicxml_4(work_dir: Path) -> None:
    original = parse_musicxml(FIXTURES / "c_major_basic.musicxml").song_score
    assert original is not None

    first = export_musicxml(original)
    second = export_musicxml(original)

    assert first.xml == second.xml
    assert first.xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    assert '<score-partwise version="4.0">' in first.xml
    assert "<score-part id=" in first.xml
    assert "Music21</creator>" not in first.xml


def test_write_musicxml_writes_utf8(work_dir: Path) -> None:
    original = parse_musicxml(FIXTURES / "a_minor.musicxml").song_score
    assert original is not None
    target = work_dir / "nested" / "score.musicxml"

    result = write_musicxml(original, target, title="小调测试")

    assert target.is_file()
    assert target.read_text(encoding="utf-8") == result.xml
    assert "小调测试" in result.xml


# ------------------------------------------------------------------- HTTP
def _api(work_dir: Path, score: SongScore):
    store = Store(connect(work_dir / "app" / "midi.sqlite3"))
    client = TestClient(create_app(store=store))
    song = store.create_song("API export")
    revision = store.add_revision(song["id"], score, source="omr")
    return client, store, song, revision


def test_api_exports_current_revision(work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=4.0),))
    client, _store, song, revision = _api(work_dir, score)

    response = client.get(f"/api/v1/songs/{song['id']}/score/musicxml?source=revision")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(MUSICXML_MEDIA_TYPE)
    assert response.headers["X-Score-Revision"] == str(revision["revision_no"])
    assert "<score-partwise" in response.text
    assert "<step>C</step>" in response.text


def test_api_export_reflects_a_manual_edit(work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=4.0),))
    client, store, song, _revision = _api(work_dir, score)
    edited = _build_score((MusicNote(pitch=62, start_beat=0.0, duration=4.0),))
    store.add_revision(song["id"], edited, source="manual")

    response = client.get(f"/api/v1/songs/{song['id']}/score/musicxml?source=revision")

    assert response.status_code == 200, response.text
    assert response.headers["X-Score-Source"] == "manual"
    assert response.headers["X-Score-Revision"] == "2"
    exported = work_dir / "api-export.musicxml"
    exported.write_text(response.text, encoding="utf-8")
    reparsed = parse_musicxml(exported).song_score
    assert reparsed is not None
    assert [note.pitch for note in reparsed.all_notes] == [62]


def test_api_export_can_be_downloaded(work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=4.0),))
    client, _store, song, _revision = _api(work_dir, score)

    response = client.get(
        f"/api/v1/songs/{song['id']}/score/musicxml?source=revision&download=true"
    )

    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    assert disposition.endswith('.musicxml"')


def test_api_recognition_source_still_requires_omr_asset(work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=4.0),))
    client, _store, song, _revision = _api(work_dir, score)

    response = client.get(f"/api/v1/songs/{song['id']}/score/musicxml")

    assert response.status_code == 404
    assert "recognition run" in response.json()["detail"]


def test_api_export_unknown_song_is_404(work_dir: Path) -> None:
    score = _build_score((MusicNote(pitch=60, start_beat=0.0, duration=4.0),))
    client, _store, _song, _revision = _api(work_dir, score)

    response = client.get("/api/v1/songs/nope/score/musicxml?source=revision")

    assert response.status_code == 404
