"""Tests for preserving recognized song titles and lyrics across score edits."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    MusicNote,
    Part,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    with_measure_notes,
)
from backend.music.musicxml_export import export_musicxml
from backend.storage.db import Store, connect
from backend.storage.score_codec import score_to_dict


def _sample_score_with_lyrics() -> SongScore:
    notes = (
        MusicNote(69, 0.0, 1.0, part_id="P1", staff_id=1, voice_id=1),
        MusicNote(72, 1.0, 2.5, part_id="P1", staff_id=1, voice_id=1),
        MusicNote(74, 3.5, 0.5, part_id="P1", staff_id=1, voice_id=1),
    )
    measures = with_measure_notes(
        (Measure(1, 0.0, 3.0), Measure(2, 3.0, 3.0)),
        notes,
    )
    return SongScore(
        song_id="dolce-test",
        title="世上之光",
        key="F major",
        tempo=88.0,
        time_signature=TimeSignature(6, 8),
        tempo_map=(TempoMark(0.0, 88.0),),
        measures=measures,
        sections=(Section("melody", 1, 2),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=2, intro_bars=0, outro_bars=0),
        notes=notes,
        parts=(Part("P1", "Melody", (1,)),),
        metadata={
            "source_type": "jianpu",
            "dolce_svg": "<svg>initial</svg>",
            "lyric_alignments": [
                {"lyric_id": "l1", "syllable": "听", "start_beat": 0.0, "end_beat": 1.0, "line": 0},
                {"lyric_id": "l2", "syllable": "众", "start_beat": 0.0, "end_beat": 1.0, "line": 1},
                {"lyric_id": "l3", "syllable": "天", "start_beat": 1.0, "end_beat": 3.5, "line": 0},
                {"lyric_id": "l4", "syllable": "使", "start_beat": 3.5, "end_beat": 4.0, "line": 0},
            ],
        },
    )


def test_export_musicxml_preserves_multi_line_lyrics_without_duplicating_ties() -> None:
    score = _sample_score_with_lyrics()
    exported = export_musicxml(score)
    root = ET.fromstring(exported.xml)

    assert (root.findtext("work/work-title") or "").strip() == "世上之光"
    lyrics_texts = [el.text for el in root.findall(".//lyric/text")]
    assert lyrics_texts == ["听", "众", "天", "使"]


def test_edited_score_musicxml_and_live_svg_keep_recognized_title_and_lyrics(tmp_path: Path) -> None:
    db_path = tmp_path / "workbench.db"
    store = Store(connect(db_path))
    song = store.create_song("mmexport1797144204877")
    score = _sample_score_with_lyrics()
    store.add_revision(song["id"], score, source="omr", validation={"ok": True})
    store.close()

    client = TestClient(create_app(db_path=str(db_path)))

    edited_payload = score_to_dict(score)
    edited_payload["notes"][0]["pitch"] = 71  # B4 instead of A4
    patch_resp = client.patch(
        f"/api/v1/songs/{song['id']}/score",
        json={"score": edited_payload, "message": "fix note 1"},
    )
    assert patch_resp.status_code == 200

    xml_resp = client.get(f"/api/v1/songs/{song['id']}/score/musicxml?source=revision")
    assert xml_resp.status_code == 200
    assert "<work-title>世上之光</work-title>" in xml_resp.text
    assert "mmexport1797144204877" not in xml_resp.text
    assert "<text>听</text>" in xml_resp.text
    assert "<text>众</text>" in xml_resp.text

    svg_resp = client.post(
        f"/api/v1/songs/{song['id']}/jianpu-svg",
        json={"notes": edited_payload["notes"]},
    )
    assert svg_resp.status_code == 200
    svg = svg_resp.json()["svg"]
    assert "世上之光" in svg
    assert "mmexport1797144204877" not in svg
    assert "听" in svg
    assert "众" in svg
