from __future__ import annotations

from pathlib import Path
import pytest

from backend.omr.dolce_jianpu import (
    DOLCE_JIANPU_ENGINE,
    build_score_from_dolce_musicxml,
    find_dolce_binary,
    recognize_jianpu_with_dolce,
)


def test_build_score_from_dolce_musicxml_merges_ties_and_builds_segments(tmp_path: Path) -> None:
    xml_path = tmp_path / "sample.musicxml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <work><work-title>测试诗歌</work-title></work>
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>3</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <direction placement="above"><direction-type><words>【Verse】</words></direction-type></direction>
      <barline location="left"><repeat direction="forward"/></barline>
      <harmony><root><root-step>A</root-step></root><kind text="">major</kind></harmony>
      <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>48</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>48</duration><type>quarter</type></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>48</duration><type>quarter</type><tie type="start"/></note>
      <note><pitch><step>E</step><octave>5</octave></pitch><duration>48</duration><type>quarter</type><tie type="stop"/></note>
    </measure>
    <measure number="2">
      <barline location="left"><ending number="1" type="start"/></barline>
      <harmony><root><root-step>D</root-step></root><kind text="">major</kind></harmony>
      <harmony><root><root-step>E</root-step></root><kind text="">major</kind><offset>96</offset></harmony>
      <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>192</duration><type>whole</type><tie type="start"/></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <barline location="left"><ending number="2" type="start"/></barline>
      <direction placement="above"><direction-type><words>【Chorus】</words></direction-type></direction>
      <harmony><root><root-step>A</root-step></root><kind text="">major</kind></harmony>
      <note><pitch><step>F</step><alter>1</alter><octave>5</octave></pitch><duration>96</duration><type>half</type><tie type="stop"/></note>
      <note><pitch><step>A</step><octave>5</octave></pitch><duration>96</duration><type>half</type></note>
      <barline location="right"><ending number="2" type="stop"/></barline>
    </measure>
  </part>
</score-partwise>
""",
        encoding="utf-8",
    )
    res = build_score_from_dolce_musicxml(xml_path)
    sc = res.song_score
    assert res.engine == DOLCE_JIANPU_ENGINE
    assert sc.title == "测试诗歌"
    assert sc.key == "A major"
    assert len(sc.measures) == 3
    # Intra-bar tie in bar 1 merged (48+48 -> 2.0 beats)
    assert sc.notes[2].duration == pytest.approx(2.0)
    assert sc.metadata["tied_notes"] == 2
    assert sc.metadata["playback_order"] == [1, 2, 1, 3]
    assert [s["name"] for s in sc.metadata["segments"]] == [
        "Verse",
        "Verse（第2遍）",
        "Chorus",
    ]


def test_build_score_from_dolce_musicxml_multibar_volta_interlude_and_lyric_pickup(tmp_path: Path) -> None:
    xml_path = tmp_path / "multibar_volta.musicxml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>3</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <direction placement="above"><direction-type><words>Verse</words></direction-type></direction>
      <barline location="left"><repeat direction="forward"/></barline>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><lyric><text>献</text></lyric></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>144</duration><type>half</type><dot/><lyric><text>上</text></lyric></note>
    </measure>
    <measure number="2">
      <direction placement="above"><direction-type><words>Chorus</words></direction-type></direction>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>72</duration><type>quarter</type><dot/></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>24</duration><type>eighth</type><lyric><text>我</text></lyric></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>96</duration><type>half</type><lyric><text>的</text></lyric></note>
    </measure>
    <measure number="3">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>192</duration><type>whole</type><lyric><text>你。</text></lyric></note>
    </measure>
    <measure number="4">
      <note><pitch><step>C</step><alter>1</alter><octave>5</octave></pitch><duration>192</duration><type>whole</type><lyric><text>间奏</text></lyric></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="5">
      <barline location="left"><ending number="2" type="start"/></barline>
      <direction placement="above"><direction-type><words>Bridge</words></direction-type></direction>
      <note><rest/><duration>192</duration><type>whole</type></note>
      <barline location="right"><ending number="2" type="stop"/></barline>
    </measure>
    <measure number="6">
      <note><rest/><duration>144</duration><type>half</type><dot/></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>48</duration><type>quarter</type><lyric><text>赐</text></lyric></note>
    </measure>
  </part>
</score-partwise>
""",
        encoding="utf-8",
    )
    res = build_score_from_dolce_musicxml(xml_path)
    sc = res.song_score
    # Pass 1 plays bars 1,2,3,4 -> repeats to 1,2 -> skips bars 3,4 (volta=1) -> plays 5,6
    assert sc.metadata["playback_order"] == [1, 2, 3, 4, 1, 2, 5, 6]
    segs = sc.metadata["segments"]
    assert [s["name"] for s in segs] == [
        "Verse",
        "Chorus",
        "间奏",
        "Verse（第2遍）",
        "Chorus（第2遍）",
        "间奏（第2遍）",
        "Bridge",
    ]
    chorus_seg = next(s for s in segs if s["name"] == "Chorus")
    assert chorus_seg["start_offset_beats"] == pytest.approx(1.5)
    bridge_seg = next(s for s in segs if s["name"] == "Bridge")
    assert bridge_seg["start_bar"] == 6
    assert bridge_seg["start_offset_beats"] == pytest.approx(3.0)


def test_recognize_jianpu_with_dolce_on_sample_image() -> None:
    import os

    sample_env = os.environ.get("DOLCE_SAMPLE_IMAGE", "").strip()
    if not sample_env:
        pytest.skip("DOLCE_SAMPLE_IMAGE not set")
    sample_img = Path(sample_env)
    if find_dolce_binary() is None or not sample_img.is_file():
        pytest.skip("dolce CLI binary or sample score image not present")
    res = recognize_jianpu_with_dolce(sample_img)
    sc = res.song_score
    assert res.engine == DOLCE_JIANPU_ENGINE
    assert len(sc.measures) == 45
    assert sc.metadata["playback_order"][:10] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    # Multi-bar volta=1 (bars 26..29) skipped cleanly on pass 2 (25 -> 30)
    order = sc.metadata["playback_order"]
    second_25_idx = [i for i, b in enumerate(order) if b == 25][1]
    assert order[second_25_idx + 1] == 30
    # Dolce native SVG generated and stored
    assert "<svg" in sc.metadata.get("dolce_svg", "")
    # Lyric-driven pickup offset on Chorus (bar 18) and Bridge (bar 33)
    segs = {s["name"]: s for s in sc.metadata["segments"]}
    assert segs["Chorus"]["start_offset_beats"] == pytest.approx(1.5)
    assert segs["Bridge"]["start_offset_beats"] == pytest.approx(3.0)
    assert any(abs(n.duration - 0.25) < 1e-4 for n in sc.notes)
    assert sc.metadata["tied_notes"] > 0


def test_split_merged_measure_and_recover_underlined_low_octave(tmp_path: Path) -> None:
    xml_path = tmp_path / "merged_and_low_dot.musicxml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>24</duration></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>12</duration></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>12</duration></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>144</duration></note>
    </measure>
    <measure number="2">
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>144</duration></note>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>24</duration></note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>24</duration></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>96</duration></note>
      <note><pitch><step>C</step><octave>5</octave></pitch><duration>48</duration></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>24</duration></note>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>24</duration></note>
    </measure>
  </part>
</score-partwise>
""",
        encoding="utf-8",
    )
    res = build_score_from_dolce_musicxml(xml_path)
    sc = res.song_score
    # Merged 8-beat measure 2 splits into measures 2 and 3 (4 beats each), zero warnings
    assert len(sc.measures) == 3
    assert [m.duration for m in sc.measures] == [4.0, 4.0, 4.0]
    assert not res.warnings
    # Without CV octave-dot evidence, melodic leap alone must NOT auto-override pitch
    assert sc.measures[0].notes[1].pitch == 71
    assert sc.measures[0].notes[2].pitch == 71
    assert sc.metadata["octave_fixed_count"] == 0
    assert len(sc.metadata["octave_fixes"]) == 2
    assert sc.metadata["octave_fixes"][0]["applied"] is False
    assert sc.metadata["octave_fixes"][0]["suggested_pitch"] == 59
    assert sc.metadata["octave_fixes"][0]["evidence_source"] == "melodic_contour_only"
    # Legitimate C5 -> B4 -> A4 in bar 3 stays B4 (71)
    assert sc.measures[2].notes[2].pitch == 71


def test_octave_jump_with_cv_dots_and_pickup_and_chord_remap(tmp_path: Path) -> None:
    from backend.models.song_score import MusicNote
    from backend.omr.dolce_jianpu import (
        _assess_pickup_bar,
        _fix_underlined_octave_jumps,
        _remap_chord_offset,
    )
    from backend.omr.rhythm_repair import NoteCVEvidence

    notes = [
        MusicNote(pitch=60, start_beat=0.0, duration=0.5),
        MusicNote(pitch=71, start_beat=0.5, duration=0.25),
        MusicNote(pitch=71, start_beat=0.75, duration=0.25),
        MusicNote(pitch=62, start_beat=1.0, duration=3.0),
    ]
    # CV below-dot triggers high-confidence recovery on idx 1; above-dot protects idx 2
    cv_map = {
        1: NoteCVEvidence(octave_dots_below=1, octave_dot_confidence=0.92),
        2: NoteCVEvidence(octave_dots_above=1, octave_dot_confidence=0.90),
    }
    fixed, fixed_count, recs = _fix_underlined_octave_jumps(
        notes, tonic_pc=0, base_octave=4, cv_by_note_idx=cv_map
    )
    assert fixed_count == 1
    assert fixed[1].pitch == 59
    assert fixed[2].pitch == 71
    assert recs[0]["applied"] is True
    assert recs[0]["evidence_source"] == "cv_octave_dot"
    assert recs[1]["applied"] is False
    assert recs[1]["reason"] == "cv_above_octave_dot_protects_high_pitch"

    # Pickup assessment: bar 1 clean anacrusis vs interior incomplete bar
    is_pk1, pend1, _ = _assess_pickup_bar(
        bar_no=1,
        total_dur=1.0,
        bar_beats=4.0,
        is_final_bar=False,
        implicit_attr=False,
        sub_count=1,
        xml_sec_name="",
        xml_rep_start=False,
        starts_with_melody=True,
    )
    assert is_pk1 is True and pend1 is False

    is_pk_mid, pend_mid, reason_mid = _assess_pickup_bar(
        bar_no=5,
        total_dur=2.5,
        bar_beats=4.0,
        is_final_bar=False,
        implicit_attr=False,
        sub_count=1,
        xml_sec_name="",
        xml_rep_start=False,
        starts_with_melody=True,
    )
    assert is_pk_mid is False and pend_mid is True
    assert reason_mid == "interior_incomplete_bar_lacks_pickup_evidence"

    # Piecewise chord timeline mapping: orig [1.0, 1.0, 1.5, 0.25, 0.5] -> repaired [1.0, 0.5, 0.75, 0.25, 0.5]
    # Chord at orig offset 2.0 (start of 3rd note) maps to 1.5 (start of repaired 3rd note)
    remapped = _remap_chord_offset(2.0, [1.0, 1.0, 1.5, 0.25, 0.5], [1.0, 0.5, 0.75, 0.25, 0.5])
    assert remapped == pytest.approx(1.5)

    # Interior incomplete bar in MusicXML is flagged pending_confirmation
    xml_path = tmp_path / "interior_incomplete.musicxml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>0</fifths></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>192</duration></note>
    </measure>
    <measure number="2">
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>48</duration></note>
      <note><pitch><step>E</step><octave>4</octave></pitch><duration>72</duration></note>
    </measure>
    <measure number="3">
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>192</duration></note>
    </measure>
  </part>
</score-partwise>
""",
        encoding="utf-8",
    )
    res2 = build_score_from_dolce_musicxml(xml_path)
    assert len(res2.song_score.metadata.get("pickup_candidates_pending", [])) == 1
    assert res2.song_score.metadata["pickup_candidates_pending"][0]["bar"] == 2
    assert res2.song_score.statistics["pickup_pending_count"] == 1 if hasattr(res2.song_score, "statistics") else res2.statistics["pickup_pending_count"] == 1


def test_build_score_from_dolce_musicxml_multiverse_lyrics_and_6_8(tmp_path: Path) -> None:
    xml_path = tmp_path / "silent_night.musicxml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1">
  <work><work-title>平安夜</work-title></work>
  <part-list><score-part id="P1"><part-name>Melody</part-name></score-part></part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>48</divisions>
        <key><fifths>-2</fifths></key>
        <time><beats>6</beats><beat-type>8</beat-type></time>
      </attributes>
      <harmony><root><root-step>B</root-step><root-alter>-1</root-alter></root><kind text="">major</kind></harmony>
      <note>
        <pitch><step>F</step><octave>4</octave></pitch><duration>36</duration><type>eighth</type><dot/>
        <lyric number="1"><text>平</text></lyric>
        <lyric number="2"><text>平</text></lyric>
        <lyric number="3"><text>平</text></lyric>
      </note>
      <note>
        <pitch><step>G</step><octave>4</octave></pitch><duration>12</duration><type>16th</type>
        <lyric number="1"><text>安</text></lyric>
        <lyric number="2"><text>安</text></lyric>
        <lyric number="3"><text>安</text></lyric>
      </note>
      <note>
        <pitch><step>F</step><octave>4</octave></pitch><duration>24</duration><type>eighth</type>
        <lyric number="1"><text>夜，</text></lyric>
        <lyric number="2"><text>夜，</text></lyric>
        <lyric number="3"><text>夜，</text></lyric>
      </note>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>72</duration><type>quarter</type><dot/></note>
    </measure>
  </part>
</score-partwise>
""",
        encoding="utf-8",
    )
    res = build_score_from_dolce_musicxml(xml_path)
    sc = res.song_score
    assert sc.key == "Bb major"
    assert str(sc.time_signature) == "6/8"
    assert sc.metadata["lyrics"] == [
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 0},
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 1},
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 2},
    ]


