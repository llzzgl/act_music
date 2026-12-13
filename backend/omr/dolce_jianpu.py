"""Local high-speed Jianpu (and staff) OMR via the MIT-licensed ``dolce`` CLI.

Runs ``dolce omr <image> --kind=jianpu -f musicxml -o <xml>`` locally (no
external API calls), parses the resulting MusicXML (notes, ties, chords,
repeat barlines, 1st/2nd endings, section labels, lyrics), and builds a
``ScoreRecognitionResult`` with unrolled ``playback_order`` and ``segments``.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.models.chord_event import ChordEvent, ChordSource
from backend.models.song_score import (
    VOICE_RIGHT,
    ArrangementConfig,
    KeySignatureEvent,
    Measure,
    MusicNote,
    Part,
    Rest,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
    with_measure_notes,
)
from backend.music.phrase_analysis import analyze_bar_pickup
from backend.music.theory import key_fifths, parse_chord_symbol, parse_key_name
from backend.omr.gemini_jianpu import unroll_repeat_bars
from backend.omr.jianpu_recognition import DEFAULT_TEMPO, DEFAULT_TIME_SIGNATURE
from backend.omr.rhythm_repair import (
    NoteCVEvidence,
    VerifiedRhythmLibrary,
    extract_cv_bar_features,
    repair_bar_durations,
)

DOLCE_JIANPU_ENGINE = "dolce_jianpu"
PROJECT_ROOT = Path(__file__).resolve().parents[2]

_FIFTHS_TO_MAJOR = {
    -7: "Cb major",
    -6: "Gb major",
    -5: "Db major",
    -4: "Ab major",
    -3: "Eb major",
    -2: "Bb major",
    -1: "F major",
    0: "C major",
    1: "G major",
    2: "D major",
    3: "A major",
    4: "E major",
    5: "B major",
    6: "F# major",
    7: "C# major",
}

_STEP_SEMITONE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

_KIND_SUFFIX = {
    "major": "",
    "minor": "m",
    "dominant": "7",
    "major-seventh": "maj7",
    "minor-seventh": "m7",
    "diminished": "dim",
    "diminished-seventh": "dim7",
    "half-diminished": "m7b5",
    "augmented": "aug",
    "suspended-fourth": "sus4",
    "suspended-second": "sus2",
    "major-sixth": "6",
    "minor-sixth": "m6",
    "dominant-ninth": "9",
    "major-ninth": "maj9",
    "minor-ninth": "m9",
    "power": "5",
}


class DolceJianpuError(RuntimeError):
    """Raised when the local ``dolce`` CLI cannot recognize a score."""


def find_dolce_binary() -> Path | None:
    """Locate the ``dolce`` CLI binary from env, project ``bin/``, or ``PATH``."""
    env_path = os.environ.get("DOLCE_CLI_PATH", "").strip()
    if env_path:
        candidate = Path(env_path).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate

    bin_root = PROJECT_ROOT / "bin"
    if bin_root.is_dir():
        for match in sorted(bin_root.rglob("dolce")):
            if match.is_file() and os.access(match, os.X_OK):
                return match

    which_path = shutil.which("dolce")
    if which_path:
        return Path(which_path)
    return None


def is_dolce_omr_available() -> bool:
    """Return True when the local ``dolce`` CLI binary is installed and executable."""
    return find_dolce_binary() is not None


def _alter_str(raw: str | None) -> str:
    if not raw:
        return ""
    try:
        val = int(float(raw))
    except ValueError:
        return ""
    if val == 1:
        return "#"
    if val == -1:
        return "b"
    if val == 2:
        return "##"
    if val == -2:
        return "bb"
    return ""


def _parse_harmony_symbol(harmony_el: ET.Element) -> str | None:
    root_step = (harmony_el.findtext("root/root-step") or "").strip().upper()
    if not root_step:
        return None
    root_alter = _alter_str(harmony_el.findtext("root/root-alter"))
    kind_el = harmony_el.find("kind")
    suffix = ""
    if kind_el is not None:
        text_attr = (kind_el.attrib.get("text") or "").strip()
        kind_val = (kind_el.text or "").strip().lower()
        suffix = text_attr if text_attr else _KIND_SUFFIX.get(kind_val, "")
    bass_step = (harmony_el.findtext("bass/bass-step") or "").strip().upper()
    bass_alter = _alter_str(harmony_el.findtext("bass/bass-alter"))
    bass = f"/{bass_step}{bass_alter}" if bass_step else ""
    symbol = f"{root_step}{root_alter}{suffix}{bass}"
    try:
        spec, _, _ = parse_chord_symbol(symbol)
        return spec.symbol
    except ValueError:
        return None


def _pitch_to_midi(pitch_el: ET.Element) -> int:
    step = (pitch_el.findtext("step") or "C").strip().upper()
    octave = int(pitch_el.findtext("octave") or "4")
    alter_raw = pitch_el.findtext("alter")
    alter = int(round(float(alter_raw))) if alter_raw else 0
    midi = (octave + 1) * 12 + _STEP_SEMITONE.get(step, 0) + alter
    return max(0, min(127, midi))


def _dolce_version(binary: Path) -> str:
    # Extract version from parent folder name if available (e.g., dolce-cli-0.9.0-darwin-arm64)
    m = re.search(r"dolce-cli-([0-9]+\.[0-9]+\.[0-9]+)", str(binary))
    if m:
        return m.group(1)
    return "0.9.0"


_NON_SINGING_LYRIC_RE = re.compile(
    r"^(?:间奏\d*|前奏|尾奏|结束句.*|反复.*|bridge|verse|chorus|intro|outro|coda|segno|d\.?c\.?.*|d\.?s\.?.*|to\s+chorus|to\s+coda|al\s+coda|[\d\s\W]+)$",
    re.IGNORECASE,
)


def _is_singing_lyric(text: str) -> bool:
    """Return True when ``text`` represents actual sung lyrics rather than score/section cues."""
    cleaned = re.sub(r"[，。、！？；：“”‘’（）()【】\[\]\s\.,!?:\-]+", "", text or "")
    if not cleaned:
        return False
    if "间奏" in cleaned or "结束句" in cleaned:
        return False
    return not bool(_NON_SINGING_LYRIC_RE.match(cleaned))


def _split_merged_measure_events(
    events: list[tuple[str, int, float, bool, bool, dict[int, str], bool]],
    bar_chords: list[tuple[float, str]],
    bar_beats: float,
    sub_count: int,
) -> list[tuple[list[tuple[str, int, float, bool, bool, dict[int, str], bool]], list[tuple[float, str]]]]:
    """Split a merged multi-bar XML measure (missed barline) into ``sub_count`` bars."""
    buckets: list[list[tuple[str, int, float, bool, bool, dict[int, str], bool]]] = [[] for _ in range(sub_count)]
    sub_idx = 0
    sub_cursor = 0.0
    for kind, midi, dur, has_start, has_stop, lyr, has_fermata in events:
        rem_dur = dur
        cur_stop = has_stop
        cur_lyr = lyr
        while rem_dur > 1e-4:
            if sub_idx >= sub_count - 1:
                buckets[sub_idx].append((kind, midi, rem_dur, has_start, cur_stop, cur_lyr, has_fermata))
                sub_cursor += rem_dur
                break
            space = bar_beats - sub_cursor
            if rem_dur <= space + 1e-4:
                buckets[sub_idx].append((kind, midi, rem_dur, has_start, cur_stop, cur_lyr, has_fermata))
                sub_cursor += rem_dur
                if sub_cursor >= bar_beats - 1e-4:
                    sub_idx += 1
                    sub_cursor = 0.0
                break
            if space > 1e-4:
                buckets[sub_idx].append(
                    (kind, midi, space, kind == "note", cur_stop, cur_lyr, False)
                )
                rem_dur -= space
                cur_stop = kind == "note"
                cur_lyr = {}
            sub_idx += 1
            sub_cursor = 0.0

    chord_buckets: list[list[tuple[float, str]]] = [[] for _ in range(sub_count)]
    for beat_off, sym in bar_chords:
        c_idx = min(sub_count - 1, max(0, int((beat_off + 1e-4) // bar_beats)))
        chord_buckets[c_idx].append((max(0.0, beat_off - c_idx * bar_beats), sym))

    return [(buckets[i], chord_buckets[i]) for i in range(sub_count) if buckets[i]]


def _fix_underlined_octave_jumps(
    notes: list[MusicNote],
    *,
    tonic_pc: int,
    base_octave: int = 4,
    cv_by_note_idx: dict[int, NoteCVEvidence] | None = None,
    min_auto_confidence: float = 0.75,
) -> tuple[list[MusicNote], int, list[dict[str, Any]]]:
    """Evaluate octave-jump candidates using visual octave-dot evidence first.

    Generates ``(original, +12, -12)`` candidates for underlined notes with
    sharp leaps, prioritizes CV octave-dot evidence from the source image, and
    forbids automatic pitch overrides when confidence is below
    ``min_auto_confidence``.
    """
    if len(notes) < 3:
        return notes, 0, []
    tonic_midi = (base_octave + 1) * 12 + tonic_pc
    fixed = list(notes)
    fixed_count = 0
    records: list[dict[str, Any]] = []
    i = 0
    while i < len(fixed):
        p = fixed[i].pitch
        if fixed[i].duration >= 1.0 - 1e-6 or not (tonic_midi <= p < tonic_midi + 12):
            i += 1
            continue
        j = i + 1
        while (
            j < len(fixed)
            and j - i < 3
            and fixed[j].pitch == p
            and fixed[j].duration < 1.0 - 1e-6
            and fixed[j].start_beat - fixed[j - 1].end_beat <= 0.5
        ):
            j += 1
        if i > 0 and j < len(fixed):
            prev_n = fixed[i - 1]
            next_n = fixed[j]
            if (
                fixed[i].start_beat - prev_n.end_beat <= 1.0
                and next_n.start_beat - fixed[j - 1].end_beat <= 1.0
                and p - prev_n.pitch >= 8
                and p - next_n.pitch >= 8
                and p - 12 >= 36
            ):
                orig_cost = (p - prev_n.pitch) + (p - next_n.pitch)
                up_p = min(127, p + 12)
                down_p = p - 12
                up_cost = abs(up_p - prev_n.pitch) + abs(up_p - next_n.pitch)
                down_cost = abs(down_p - prev_n.pitch) + abs(down_p - next_n.pitch)
                if down_cost <= orig_cost - 10:
                    candidates = [
                        {"pitch": p, "label": "original", "leap_cost": round(orig_cost, 2)},
                        {"pitch": up_p, "label": "octave_up", "leap_cost": round(up_cost, 2)},
                        {"pitch": down_p, "label": "octave_down", "leap_cost": round(down_cost, 2)},
                    ]
                    for k in range(i, j):
                        cv_ev = cv_by_note_idx.get(k) if cv_by_note_idx else None
                        if cv_ev is not None and cv_ev.octave_dots_above > 0:
                            records.append(
                                {
                                    "note_index": k,
                                    "start_beat": round(fixed[k].start_beat, 4),
                                    "before_pitch": p,
                                    "after_pitch": p,
                                    "suggested_pitch": p,
                                    "candidates": candidates,
                                    "reason": "cv_above_octave_dot_protects_high_pitch",
                                    "evidence_source": "cv_octave_dot",
                                    "confidence": round(cv_ev.octave_dot_confidence, 3),
                                    "applied": False,
                                }
                            )
                            continue
                        if (
                            cv_ev is not None
                            and cv_ev.octave_dots_below > 0
                            and cv_ev.octave_dot_confidence >= min_auto_confidence
                        ):
                            conf = max(cv_ev.octave_dot_confidence, 0.85)
                            fixed[k] = replace(fixed[k], pitch=down_p)
                            fixed_count += 1
                            records.append(
                                {
                                    "note_index": k,
                                    "start_beat": round(fixed[k].start_beat, 4),
                                    "before_pitch": p,
                                    "after_pitch": down_p,
                                    "suggested_pitch": down_p,
                                    "candidates": candidates,
                                    "reason": "cv_below_octave_dot_and_leap",
                                    "evidence_source": "cv_octave_dot",
                                    "confidence": round(conf, 3),
                                    "applied": True,
                                }
                            )
                        else:
                            records.append(
                                {
                                    "note_index": k,
                                    "start_beat": round(fixed[k].start_beat, 4),
                                    "before_pitch": p,
                                    "after_pitch": p,
                                    "suggested_pitch": down_p,
                                    "candidates": candidates,
                                    "reason": "melodic_leap_without_cv_octave_dot",
                                    "evidence_source": "melodic_contour_only",
                                    "confidence": 0.55,
                                    "applied": False,
                                }
                            )
                    i = j
                    continue
        i = j
    return fixed, fixed_count, records


def _assess_pickup_bar(
    *,
    bar_no: int,
    total_dur: float,
    bar_beats: float,
    is_final_bar: bool,
    implicit_attr: bool,
    sub_count: int,
    xml_sec_name: str,
    xml_rep_start: bool,
    starts_with_melody: bool,
) -> tuple[bool, bool, str]:
    """Assess whether an incomplete bar is a genuine pickup or an error."""
    if is_final_bar or total_dur >= bar_beats - 0.05:
        return False, False, "complete_or_final"
    if total_dur < 0.25 or total_dur > bar_beats - 0.5 + 1e-6:
        return False, False, "outside_pickup_range"
    is_clean_subdiv = abs(total_dur * 2.0 - round(total_dur * 2.0)) <= 1e-4
    if not is_clean_subdiv:
        return False, True, "non_standard_incomplete_duration"
    if implicit_attr:
        return True, False, "musicxml_implicit_pickup"
    if bar_no == 1 and sub_count == 1 and starts_with_melody:
        return True, False, "bar1_clean_anacrusis"
    if (xml_sec_name or xml_rep_start) and sub_count == 1 and starts_with_melody:
        return True, False, "section_boundary_anacrusis"
    return False, True, "interior_incomplete_bar_lacks_pickup_evidence"


def _remap_chord_offset(
    beat_off: float,
    orig_durations: Sequence[float],
    repaired_durations: Sequence[float],
) -> float:
    """Remap a chord beat offset from original event timeline to repaired timeline."""
    if not orig_durations or len(orig_durations) != len(repaired_durations):
        return beat_off
    orig_cursor = 0.0
    rep_cursor = 0.0
    for o_dur, r_dur in zip(orig_durations, repaired_durations):
        o_end = orig_cursor + o_dur
        if beat_off <= o_end + 1e-6:
            frac = ((beat_off - orig_cursor) / o_dur) if o_dur > 1e-6 else 0.0
            frac = max(0.0, min(1.0, frac))
            return rep_cursor + frac * r_dur
        orig_cursor = o_end
        rep_cursor += r_dur
    return rep_cursor


def render_dolce_jianpu_svg(
    input_path: str | Path,
    *,
    binary: Path | None = None,
    timeout: float = 30.0,
) -> str | None:
    """Render a Dolce MusicXML / .123 file to native Jianpu SVG via ``dolce convert``."""
    resolved_bin = binary or find_dolce_binary()
    src = Path(input_path)
    if resolved_bin is None or not src.is_file():
        return None
    with tempfile.TemporaryDirectory(prefix="dolce_svg_") as tmp_dir:
        out_svg = Path(tmp_dir) / "jianpu.svg"
        try:
            proc = subprocess.run(
                [
                    str(resolved_bin),
                    "convert",
                    str(src),
                    "-f",
                    "svg",
                    "--view=jianpu",
                    "-o",
                    str(out_svg),
                ],
                cwd=str(resolved_bin.parent),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if proc.returncode == 0 and out_svg.is_file():
                svg_text = out_svg.read_text(encoding="utf-8").strip()
                if "<svg" in svg_text:
                    return svg_text
        except Exception:
            return None
    return None


def build_score_from_dolce_musicxml(
    xml_path: str | Path,
    *,
    image_path: str | Path | None = None,
    title_override: str | None = None,
    version: str = "0.9.0",
    dolce_svg: str | None = None,
    base_octave: int = 4,
) -> Any:
    """Parse MusicXML emitted by ``dolce omr`` into ``ScoreRecognitionResult``."""
    from backend.omr.recognition import RecognitionStatus, ScoreRecognitionResult

    xml_file = Path(xml_path)
    if not xml_file.is_file():
        raise DolceJianpuError(f"dolce MusicXML not found: {xml_file}")

    try:
        tree = ET.parse(xml_file)
    except ET.ParseError as exc:
        raise DolceJianpuError(f"invalid MusicXML from dolce: {exc}") from exc

    root = tree.getroot()
    part = root.find("part")
    if part is None:
        raise DolceJianpuError("dolce MusicXML has no <part>")
    xml_measures = part.findall("measure")
    if not xml_measures:
        raise DolceJianpuError("dolce MusicXML has 0 measures")

    title = str(
        title_override
        or root.findtext("work/work-title")
        or ""
    ).strip()
    if not title and image_path is not None:
        title = Path(image_path).stem
    title = title or "Jianpu transcription"

    divisions = 48.0
    key = "C major"
    time_sig = DEFAULT_TIME_SIGNATURE
    tempo = DEFAULT_TEMPO

    # Scan initial attributes / tempo
    for m_el in xml_measures[:3]:
        div_text = m_el.findtext("attributes/divisions")
        if div_text:
            try:
                divisions = max(1.0, float(div_text))
            except ValueError:
                pass
        fifths_text = m_el.findtext("attributes/key/fifths")
        if fifths_text is not None:
            try:
                key = _FIFTHS_TO_MAJOR.get(int(fifths_text), "C major")
            except ValueError:
                pass
        beats_text = m_el.findtext("attributes/time/beats")
        btype_text = m_el.findtext("attributes/time/beat-type")
        if beats_text and btype_text:
            try:
                time_sig = TimeSignature(int(beats_text), int(btype_text))
            except ValueError:
                pass
        sound_el = m_el.find(".//sound[@tempo]")
        if sound_el is not None:
            try:
                t_val = float(sound_el.attrib["tempo"])
                if 30.0 <= t_val <= 240.0:
                    tempo = t_val
            except ValueError:
                pass

    tonic_pc, mode = parse_key_name(key)
    bar_beats = time_sig.bar_beats

    measures: list[Measure] = []
    raw_notes: list[MusicNote] = []
    tie_continues: list[bool] = []  # whether note has <tie type="stop"/>
    tie_starts: list[bool] = []     # whether note has <tie type="start"/>
    rests: list[Rest] = []
    lyrics: list[dict[str, Any]] = []
    structure_markers: list[dict[str, Any]] = []
    section_hits: list[tuple[int, str]] = []
    pickup_bars: list[dict[str, Any]] = []
    pickup_candidates_pending: list[dict[str, Any]] = []
    printed_chords: list[tuple[int, float, float, str, int, str, int | None, int]] = []
    unroll_bars: list[dict[str, Any]] = []
    bar_note_lyrics: dict[int, list[tuple[float, str]]] = {}
    bar_has_singing: dict[int, bool] = {}
    lyric_alignments: list[dict[str, Any]] = []
    active_ending: int | None = None
    warnings: list[str] = []

    start_beat = 0.0
    total_bars = len(xml_measures)
    bar_no = 0

    # Pass 1: parse all XML measures into flat bar entries so we can build a
    # song-level verified rhythm library and run targeted CV verification.
    parsed_bars: list[dict[str, Any]] = []
    for xml_idx, m_el in enumerate(xml_measures, start=1):
        div_text = m_el.findtext("attributes/divisions")
        if div_text:
            try:
                divisions = max(1.0, float(div_text))
            except ValueError:
                pass

        # Collect notes/rests and harmony offsets in measure order
        local_cursor = 0.0
        events: list[tuple[str, int, float, bool, bool, dict[int, str], bool]] = []
        bar_chords: list[tuple[float, str]] = []

        for child in m_el:
            tag = child.tag.split("}")[-1]
            if tag == "harmony":
                sym = _parse_harmony_symbol(child)
                if sym:
                    off_text = child.findtext("offset")
                    off_beats = (float(off_text) / divisions) if off_text else local_cursor
                    bar_chords.append((max(0.0, off_beats), sym))
            elif tag == "backup":
                dur_t = child.findtext("duration")
                if dur_t:
                    local_cursor = max(0.0, local_cursor - float(dur_t) / divisions)
            elif tag == "forward":
                dur_t = child.findtext("duration")
                if dur_t:
                    local_cursor += float(dur_t) / divisions
            elif tag == "note":
                if child.find("chord") is not None:
                    continue
                dur_t = child.findtext("duration")
                dur_beats = (float(dur_t) / divisions) if dur_t else 1.0
                if dur_beats <= 0:
                    continue
                is_rest = child.find("rest") is not None
                tie_types = {t.attrib.get("type") for t in child.findall("tie")}
                has_start = "start" in tie_types
                has_stop = "stop" in tie_types
                has_fermata = child.find(".//fermata") is not None
                note_lyric_map: dict[int, str] = {}
                for lyr_idx, lyr_el in enumerate(child.findall("lyric")):
                    t_txt = (lyr_el.findtext("text") or "").strip()
                    if t_txt:
                        num_attr = (lyr_el.attrib.get("number") or "").strip()
                        if num_attr.isdigit():
                            line_idx = max(0, int(num_attr) - 1)
                        else:
                            line_idx = lyr_idx
                        note_lyric_map[line_idx] = (
                            note_lyric_map.get(line_idx, "") + t_txt
                        )
                if is_rest:
                    events.append(("rest", 0, dur_beats, False, False, note_lyric_map, has_fermata))
                else:
                    pitch_el = child.find("pitch")
                    midi = _pitch_to_midi(pitch_el) if pitch_el is not None else 60
                    events.append(("note", midi, dur_beats, has_start, has_stop, note_lyric_map, has_fermata))
                local_cursor += dur_beats

        if not events:
            parsed_bars.append({"empty": True})
            continue

        # Parse directions, repeats, endings once for the XML measure
        words_list = [w.text.strip() for w in m_el.findall(".//words") if w.text and w.text.strip()]
        xml_sec_name = ""
        xml_nav_marker = ""
        for w in words_list:
            cleaned = w.strip("【】[] ")
            lower_w = cleaned.lower()
            if any(k in lower_w for k in ("d.c", "dc", "d.s", "to chorus", "to coda", "coda", "segno", "结束句", "反复")):
                xml_nav_marker = cleaned
            elif cleaned and not xml_sec_name:
                xml_sec_name = cleaned

        xml_rep_start = any(r.attrib.get("direction") == "forward" for r in m_el.findall(".//repeat"))
        xml_rep_end = any(r.attrib.get("direction") == "backward" for r in m_el.findall(".//repeat"))
        xml_volta: int | None = None
        xml_end_types: set[str] = set()
        for end_el in m_el.findall(".//ending"):
            num_s = (end_el.attrib.get("number") or "").strip()
            etype = (end_el.attrib.get("type") or "").strip().lower()
            if num_s.isdigit() and etype in {"start", "stop", "discontinue"}:
                xml_end_types.add(etype)
                if xml_volta is None:
                    xml_volta = int(num_s)

        raw_total_dur = sum(ev[2] for ev in events)
        sub_count = int(round(raw_total_dur / bar_beats)) if bar_beats > 0 else 1
        if (
            raw_total_dur >= 2.0 * bar_beats - 0.5
            and sub_count >= 2
            and abs(raw_total_dur - sub_count * bar_beats) <= 0.5
        ):
            sub_measures = _split_merged_measure_events(events, bar_chords, bar_beats, sub_count)
        else:
            sub_measures = [(events, bar_chords)]

        for sub_idx, (sub_events, sub_chords) in enumerate(sub_measures):
            parsed_bars.append(
                {
                    "empty": False,
                    "sub_events": sub_events,
                    "sub_chords": sub_chords,
                    "sub_idx": sub_idx,
                    "sub_count": len(sub_measures),
                    "is_final_bar": xml_idx == total_bars and sub_idx == len(sub_measures) - 1,
                    "implicit_attr": (m_el.attrib.get("implicit") or "").strip().lower() == "yes",
                    "xml_sec_name": xml_sec_name,
                    "xml_nav_marker": xml_nav_marker,
                    "xml_rep_start": xml_rep_start,
                    "xml_rep_end": xml_rep_end,
                    "xml_volta": xml_volta,
                    "xml_end_types": xml_end_types,
                }
            )

    rhythm_lib = VerifiedRhythmLibrary(
        [ev[2] for ev in entry["sub_events"]]  # type: ignore[index]
        for entry in parsed_bars
        if not entry.get("empty")
        and abs(sum(ev[2] for ev in entry["sub_events"]) - bar_beats) <= 0.05
    )
    cv_features = (
        extract_cv_bar_features(
            image_path,
            [0 if entry.get("empty") else len(entry["sub_events"]) for entry in parsed_bars],
        )
        if image_path is not None
        else {}
    )
    raw_note_cv_map: dict[int, NoteCVEvidence] = {}

    for entry in parsed_bars:
        bar_no += 1
        if entry.get("empty"):
            rests.append(
                Rest(
                    start_beat=start_beat,
                    duration=bar_beats,
                    part_id="P1",
                    staff_id=1,
                    voice_id=1,
                )
            )
            measures.append(Measure(measure_number=bar_no, start_beat=start_beat, duration=bar_beats))
            unroll_bars.append({"bar_number": bar_no})
            start_beat += bar_beats
            continue

        sub_events = entry["sub_events"]
        sub_chords = entry["sub_chords"]
        sub_idx = entry["sub_idx"]
        sub_count = entry["sub_count"]
        is_final_bar = entry["is_final_bar"]
        xml_sec_name = entry["xml_sec_name"]
        xml_nav_marker = entry["xml_nav_marker"]
        xml_rep_start = entry["xml_rep_start"]
        xml_rep_end = entry["xml_rep_end"]
        xml_volta = entry["xml_volta"]
        xml_end_types = entry["xml_end_types"]

        total_dur = sum(ev[2] for ev in sub_events)
        starts_with_melody = any(ev[0] == "note" for ev in sub_events[:2])
        is_clean_pickup, pickup_pending, pickup_reason = _assess_pickup_bar(
            bar_no=bar_no,
            total_dur=total_dur,
            bar_beats=bar_beats,
            is_final_bar=is_final_bar,
            implicit_attr=bool(entry.get("implicit_attr")),
            sub_count=sub_count,
            xml_sec_name=xml_sec_name,
            xml_rep_start=xml_rep_start,
            starts_with_melody=starts_with_melody,
        )
        if pickup_pending:
            pickup_candidates_pending.append(
                {
                    "bar": bar_no,
                    "beats": round(total_dur, 4),
                    "expected_beats": round(bar_beats, 4),
                    "reason": pickup_reason,
                    "status": "pending_confirmation",
                }
            )
            warnings.append(
                f"bar {bar_no}: incomplete bar ({total_dur:g}/{bar_beats:g} beats, {pickup_reason}); marked pending confirmation"
            )
        actual_bar_dur = float(total_dur) if is_clean_pickup else bar_beats
        orig_durs = [float(ev[2]) for ev in sub_events]
        is_rest_flags = [ev[0] == "rest" for ev in sub_events]
        tie_start_flags = [bool(ev[3]) for ev in sub_events]
        tie_stop_flags = [bool(ev[4]) for ev in sub_events]

        if is_clean_pickup:
            pickup_bars.append({"bar": bar_no, "beats": round(actual_bar_dur, 4), "reason": pickup_reason})
            repaired_durs = tuple(orig_durs)
        else:
            repair = repair_bar_durations(
                orig_durs,
                time_sig,
                bar_beats=actual_bar_dur,
                template_library=rhythm_lib,
                cv_evidence=cv_features.get(bar_no),
                is_rests=is_rest_flags,
                tie_starts=tie_start_flags,
                tie_continues=tie_stop_flags,
            )
            repaired_durs = repair.durations
            if abs(total_dur - bar_beats) > 0.05:
                if repair.scale_blocked:
                    actual_bar_dur = max(0.25, float(total_dur))
                    warnings.append(
                        f"bar {bar_no}: Dolce durations summed to {total_dur:g} beats; auto-scaling blocked ({repair.method}), please verify"
                    )
                elif repair.ambiguous:
                    warnings.append(
                        f"bar {bar_no}: Dolce durations summed to {total_dur:g} beats; repaired ({repair.method}, please verify) to {bar_beats:g}"
                    )
                else:
                    warnings.append(
                        f"bar {bar_no}: Dolce durations summed to {total_dur:g} beats; repaired ({repair.method}) to {bar_beats:g}"
                    )
            elif repair.internal_rhythm_error:
                warnings.append(
                    f"bar {bar_no}: total beats valid ({bar_beats:g}) but internal rhythm anomaly detected ({repair.method}); please verify"
                )

        cursor = start_beat
        bar_notes: list[MusicNote] = []
        sub_lyric_by_line: dict[int, list[str]] = {}
        bar_cv_list = cv_features.get(bar_no)
        for ev_idx, (kind, midi, _dur, has_start, has_stop, note_lyr_map, has_fermata) in enumerate(sub_events):
            if note_lyr_map:
                for l_idx, l_txt in note_lyr_map.items():
                    if l_txt:
                        sub_lyric_by_line.setdefault(l_idx, []).append(l_txt)
            scaled_dur = repaired_durs[ev_idx]
            if ev_idx == len(sub_events) - 1:
                scaled_dur = max(0.05, start_beat + actual_bar_dur - cursor)
            if kind == "rest":
                rests.append(
                    Rest(
                        start_beat=cursor,
                        duration=scaled_dur,
                        part_id="P1",
                        staff_id=1,
                        voice_id=1,
                    )
                )
            else:
                note = MusicNote(
                    pitch=midi,
                    start_beat=cursor,
                    duration=scaled_dur,
                    velocity=80,
                    voice=VOICE_RIGHT,
                    part_id="P1",
                    staff_id=1,
                    voice_id=1,
                    fermata=has_fermata,
                )
                bar_notes.append(note)
                if bar_cv_list is not None and ev_idx < len(bar_cv_list):
                    raw_note_cv_map[len(raw_notes)] = bar_cv_list[ev_idx]
                raw_notes.append(note)
                tie_starts.append(has_start)
                tie_continues.append(has_stop)
                if note_lyr_map:
                    for l_idx, l_txt in sorted(note_lyr_map.items()):
                        if l_txt and _is_singing_lyric(l_txt):
                            lyric_alignments.append(
                                {
                                    "lyric_id": f"dolce-lyr-{len(lyric_alignments) + 1}",
                                    "syllable": l_txt,
                                    "start_beat": round(cursor, 4),
                                    "end_beat": round(cursor + scaled_dur, 4),
                                    "line": l_idx,
                                    "confidence": 0.99,
                                }
                            )
                    primary_lyr = note_lyr_map.get(min(note_lyr_map), "")
                    if primary_lyr:
                        bar_note_lyrics.setdefault(bar_no, []).append((cursor - start_beat, primary_lyr))
                    if any(_is_singing_lyric(v) for v in note_lyr_map.values()):
                        bar_has_singing[bar_no] = True
            cursor += scaled_dur

        measures.append(
            Measure(
                measure_number=bar_no,
                start_beat=start_beat,
                duration=actual_bar_dur,
                notes=tuple(bar_notes),
            )
        )

        valid_chords: list[tuple[float, str, int, str, int | None, int]] = []
        for beat_off, sym in sub_chords:
            try:
                spec, bass_pc, inv = parse_chord_symbol(sym)
            except ValueError:
                continue
            remapped_off = _remap_chord_offset(beat_off, orig_durs, repaired_durs)
            off_clamped = max(0.0, min(max(0.0, actual_bar_dur - 0.25), remapped_off))
            valid_chords.append((off_clamped, spec.symbol, spec.root_pc, spec.quality, bass_pc, inv))
        valid_chords.sort(key=lambda item: item[0])
        for c_idx, (beat_off, sym, root_pc, quality, bass_pc, inv) in enumerate(valid_chords):
            local_start = 0.0 if c_idx == 0 else max(beat_off, valid_chords[c_idx - 1][0] + 0.25)
            local_end = (
                valid_chords[c_idx + 1][0]
                if c_idx + 1 < len(valid_chords)
                else actual_bar_dur
            )
            dur_c = max(0.25, local_end - local_start)
            printed_chords.append(
                (bar_no, start_beat + local_start, dur_c, sym, root_pc, quality, bass_pc, inv)
            )

        for l_idx in sorted(sub_lyric_by_line):
            lyr_text = "".join(sub_lyric_by_line[l_idx]).strip()
            if lyr_text:
                lyrics.append({"bar": bar_no, "text": lyr_text, "confidence": 0.99, "line": l_idx})
        primary_lyr_text = (
            "".join(sub_lyric_by_line.get(min(sub_lyric_by_line), [])).strip()
            if sub_lyric_by_line
            else ""
        )

        sec_name = xml_sec_name if sub_idx == 0 else ""
        nav_marker = xml_nav_marker if sub_idx == sub_count - 1 else ""
        if not nav_marker and primary_lyr_text and re.search(r"to\s+chorus", primary_lyr_text, re.I):
            nav_marker = "To Chorus"

        rep_start = xml_rep_start and sub_idx == 0
        rep_end = xml_rep_end and sub_idx == sub_count - 1
        volta: int | None = xml_volta if sub_idx == 0 else None
        end_types_seen = xml_end_types if sub_idx == 0 else set()

        if "start" in end_types_seen and "stop" not in end_types_seen and "discontinue" not in end_types_seen:
            active_ending = volta
        elif "stop" in end_types_seen or "discontinue" in end_types_seen:
            active_ending = None
        elif volta is None and active_ending is not None:
            volta = active_ending

        if not sec_name and primary_lyr_text and "间奏" in primary_lyr_text:
            sec_name = "间奏"
        elif not sec_name and volta == 2 and "start" in end_types_seen and not bar_has_singing.get(bar_no):
            sec_name = "间奏"

        if sec_name:
            section_hits.append((bar_no, sec_name))
            structure_markers.append({"bar": bar_no, "kind": "section", "label": sec_name})
        if nav_marker:
            structure_markers.append({"bar": bar_no, "kind": "navigation", "label": nav_marker})
        if rep_start:
            structure_markers.append({"bar": bar_no, "kind": "repeat_start", "label": "||:"})
        if rep_end:
            structure_markers.append({"bar": bar_no, "kind": "repeat_end", "label": ":||"})
        if volta is not None and ("start" in end_types_seen or not end_types_seen):
            structure_markers.append({"bar": bar_no, "kind": "volta", "label": f"|{volta}."})

        unroll_bars.append(
            {
                "bar_number": bar_no,
                "section": sec_name or None,
                "repeat_start": rep_start,
                "repeat_end": rep_end,
                "volta": volta,
                "nav_marker": nav_marker or None,
            }
        )
        start_beat += actual_bar_dur

    if not raw_notes:
        raise DolceJianpuError("dolce MusicXML returned no playable notes")

    # Merge tied notes using explicit MusicXML <tie type="start/stop"/>
    merged_notes: list[MusicNote] = []
    merged_cv_map: dict[int, NoteCVEvidence] = {}
    tied_count = 0
    pending_tie = False
    for raw_idx, (note, has_start, has_stop) in enumerate(zip(raw_notes, tie_starts, tie_continues)):
        if (
            (pending_tie or has_stop)
            and merged_notes
            and merged_notes[-1].pitch == note.pitch
            and abs(merged_notes[-1].end_beat - note.start_beat) < 1e-4
        ):
            prev = merged_notes[-1]
            merged_notes[-1] = replace(
                prev,
                duration=note.end_beat - prev.start_beat,
                fermata=prev.fermata or note.fermata,
            )
            tied_count += 1
        else:
            if raw_idx in raw_note_cv_map:
                merged_cv_map[len(merged_notes)] = raw_note_cv_map[raw_idx]
            merged_notes.append(note)
        pending_tie = has_start

    merged_notes, octave_fixed_count, octave_fix_records = _fix_underlined_octave_jumps(
        merged_notes,
        tonic_pc=tonic_pc,
        base_octave=base_octave,
        cv_by_note_idx=merged_cv_map,
    )

    # Build contiguous chord events covering every bar without gaps
    chords_by_bar: dict[int, list[tuple[float, float, str, int, str, int | None, int]]] = {}
    for bar_n, c_start, c_dur, sym, root_pc, quality, bass_pc, inv in printed_chords:
        chords_by_bar.setdefault(bar_n, []).append(
            (c_start, c_dur, sym, root_pc, quality, bass_pc, inv)
        )

    tonic_spec, _, _ = parse_chord_symbol(key.split()[0])
    last_chord: tuple[str, int, str, int | None, int, ChordSource] = (
        tonic_spec.symbol,
        tonic_spec.root_pc,
        tonic_spec.quality,
        None,
        0,
        ChordSource.INFERRED,
    )
    chord_events: list[ChordEvent] = []
    chord_grid: list[dict[str, Any]] = []
    for measure in measures:
        bar_n = measure.measure_number
        items = sorted(chords_by_bar.get(bar_n, []), key=lambda it: it[0])
        if items:
            cursor = measure.start_beat
            bar_end = measure.end_beat
            filtered_items: list[tuple[float, float, str, int, str, int | None, int]] = []
            for it in items:
                if not filtered_items:
                    filtered_items.append(it)
                elif it[0] - filtered_items[-1][0] >= 0.25:
                    filtered_items.append(it)
                else:
                    filtered_items[-1] = (filtered_items[-1][0], *it[1:])
            max_chords = max(1, int((bar_end - cursor) / 0.25 + 1e-6))
            filtered_items = filtered_items[:max_chords]
            for idx_c, (_c_start, _c_dur, sym, root_pc, quality, bass_pc, inv) in enumerate(filtered_items):
                seg_start = cursor
                if idx_c + 1 < len(filtered_items):
                    remaining = len(filtered_items) - 1 - idx_c
                    max_end = bar_end - 0.25 * remaining
                    seg_end = max(seg_start + 0.25, min(max_end, filtered_items[idx_c + 1][0]))
                else:
                    seg_end = bar_end
                seg_dur = max(0.05, seg_end - seg_start)
                ev = ChordEvent(
                    root_pc=root_pc,
                    quality=quality,
                    start_beat=seg_start,
                    duration=seg_dur,
                    bass_pc=bass_pc,
                    inversion=inv,
                    symbol=sym,
                    confidence=0.98,
                    source=ChordSource.PRINTED,
                )
                chord_events.append(ev)
                chord_grid.append(
                    {
                        "bar": bar_n,
                        "start_beat": seg_start,
                        "duration": seg_dur,
                        "symbol": sym,
                        "root_pc": root_pc,
                        "quality": quality,
                        "bass_pc": bass_pc,
                        "inversion": inv,
                        "source": ChordSource.PRINTED.value,
                        "confidence": 0.98,
                    }
                )
                last_chord = (sym, root_pc, quality, bass_pc, inv, ChordSource.INFERRED)
                cursor = seg_end
        else:
            sym, root_pc, quality, bass_pc, inv, fallback_src = last_chord
            ev = ChordEvent(
                root_pc=root_pc,
                quality=quality,
                start_beat=measure.start_beat,
                duration=measure.duration,
                bass_pc=bass_pc,
                inversion=inv,
                symbol=sym,
                confidence=0.75,
                source=fallback_src,
            )
            chord_events.append(ev)
            chord_grid.append(
                {
                    "bar": bar_n,
                    "start_beat": measure.start_beat,
                    "duration": measure.duration,
                    "symbol": sym,
                    "root_pc": root_pc,
                    "quality": quality,
                    "bass_pc": bass_pc,
                    "inversion": inv,
                    "source": fallback_src.value,
                    "confidence": 0.75,
                }
            )

    lyrics.sort(key=lambda item: (int(item.get("line", 0)), int(item["bar"])))
    playback_order = unroll_repeat_bars(unroll_bars)
    digest = hashlib.sha1(xml_file.read_bytes()).hexdigest()[:10]
    score = SongScore(
        song_id=f"dolce-{digest}",
        title=title,
        key=key,
        tempo=tempo,
        time_signature=time_sig,
        tempo_map=(TempoMark(0.0, tempo),),
        measures=tuple(measures),
        sections=(Section("melody", 1, len(measures)),),
        chords=tuple(ev.to_chord() for ev in chord_events),
        tracks=(),
        arrangement=ArrangementConfig(
            pattern="none", body_bars=len(measures), intro_bars=0, outro_bars=0
        ),
        metadata={
            "source_type": "jianpu",
            "engine": DOLCE_JIANPU_ENGINE,
            "model": f"dolce-cli-{version}",
            "tied_notes": tied_count,
            "base_octave": base_octave,
            "octave_fixed_count": octave_fixed_count,
            "octave_fixes": octave_fix_records,
            "pickup_bars": pickup_bars,
            **({"pickup_candidates_pending": pickup_candidates_pending} if pickup_candidates_pending else {}),
            "chord_grid": chord_grid,
            "printed_chord_count": sum(1 for ev in chord_events if ev.source is ChordSource.PRINTED),
            "lyrics": lyrics,
            **({"lyric_alignments": lyric_alignments} if lyric_alignments else {}),
            "structure_markers": structure_markers,
            "playback_order": playback_order,
            **({"dolce_svg": dolce_svg} if dolce_svg else {}),
        },
        notes=tuple(merged_notes),
        rests=tuple(rests),
        parts=(Part("P1", "Melody", (1,)),),
        key_signature_events=(
            KeySignatureEvent(beat=0.0, tonic=tonic_pc, mode=mode, fifths=key_fifths(tonic_pc, mode)),
        ),
        time_signature_events=(TimeSignatureEvent(0.0, time_sig),),
        key_signature=key,
        tonal_center=key,
    )
    score = replace(score, measures=with_measure_notes(score.measures, score.notes))

    # Build segments in musical progression order (following playback_order runs)
    # Enhance section_hits with repeat/volta-driven interlude detection:
    # 1. If a volta-1 block contains instrumental bars (e.g., 间奏 before :||) with no singing,
    #    split them out as an interlude so the vocal section doesn't swallow the turnaround.
    # 2. If a section label (e.g., Bridge) sits on an instrumental bar (e.g., |2. interlude) and
    #    singing starts on a later bar, split the instrumental bars as an interlude and move the
    #    vocal section start to where singing actually begins.
    refined_hits: list[tuple[int, str]] = []
    for b_idx, s_name in sorted(section_hits, key=lambda x: x[0]):
        # Check if section label is placed on an instrumental bar right before vocal entry
        if not bar_has_singing.get(b_idx) and s_name.lower() not in {"intro", "outro", "间奏", "前奏", "尾奏"}:
            first_vocal_bar: int | None = None
            for probe in range(b_idx + 1, min(len(measures), b_idx + 4) + 1):
                if bar_has_singing.get(probe):
                    first_vocal_bar = probe
                    break
            if first_vocal_bar is not None:
                refined_hits.append((b_idx, "间奏"))
                refined_hits.append((first_vocal_bar, s_name))
                continue
        refined_hits.append((b_idx, s_name))

    # If an instrumental interlude inside volta=1 ends with repeat_end, pull its start back to
    # include any immediately preceding non-singing bar inside the same volta=1 block.
    hit_map: dict[int, str] = {}
    for b_idx, s_name in refined_hits:
        hit_map.setdefault(b_idx, s_name)
    for idx_u, u_bar in enumerate(unroll_bars, start=1):
        if u_bar.get("volta") == 1 and hit_map.get(idx_u) == "间奏":
            probe = idx_u - 1
            while probe >= 1 and unroll_bars[probe - 1].get("volta") == 1 and not bar_has_singing.get(probe):
                if probe not in hit_map:
                    hit_map[probe] = "间奏"
                    hit_map.pop(probe + 1, None)
                probe -= 1

    bar_to_section: dict[int, str] = {}
    seen_sec_bars: set[int] = set()
    dedup_secs: list[tuple[int, str]] = []
    sorted_hits = sorted(hit_map.items(), key=lambda x: x[0])
    if sorted_hits and sorted_hits[0][0] > 1:
        dedup_secs.append((1, "Intro"))
        seen_sec_bars.add(1)
    for b_idx, s_name in sorted_hits:
        if b_idx not in seen_sec_bars:
            seen_sec_bars.add(b_idx)
            dedup_secs.append((b_idx, s_name))
    for i, (s_bar, s_name) in enumerate(dedup_secs):
        e_bar = (dedup_secs[i + 1][0] - 1) if i + 1 < len(dedup_secs) else len(measures)
        e_bar = max(s_bar, min(len(measures), e_bar))
        for b in range(s_bar, e_bar + 1):
            bar_to_section[b] = s_name[:40]

    logical_runs: list[tuple[str, int, int]] = []
    if playback_order and bar_to_section:
        cur_name = bar_to_section.get(playback_order[0], "")
        cur_bars: list[int] = [playback_order[0]] if cur_name else []
        for b in playback_order[1:]:
            b_name = bar_to_section.get(b, cur_name)
            is_jump = bool(cur_bars and b != cur_bars[-1] + 1)
            if b_name != cur_name or is_jump:
                if cur_name and cur_bars:
                    logical_runs.append((cur_name, min(cur_bars), max(cur_bars)))
                cur_name = b_name
                cur_bars = [b] if b_name else []
            else:
                if b_name:
                    cur_bars.append(b)
        if cur_name and cur_bars:
            logical_runs.append((cur_name, min(cur_bars), max(cur_bars)))

    auto_segments: list[dict[str, Any]] = []
    seen_counts: dict[str, int] = {}
    for seg_name, s_bar, e_bar in logical_runs:
        count = seen_counts.get(seg_name, 0) + 1
        seen_counts[seg_name] = count
        display_name = seg_name if count == 1 else f"{seg_name}（第{count}遍）"
        # Lyric-driven pickup offset: find first pitched note in s_bar carrying singing lyrics
        lyric_off: float | None = None
        for off_b, lyr_s in bar_note_lyrics.get(s_bar, []):
            if _is_singing_lyric(lyr_s):
                lyric_off = round(off_b * 4.0) / 4.0
                break
        if lyric_off is not None:
            off_beats = lyric_off
        else:
            _pk, off_beats = analyze_bar_pickup(score, s_bar)
        auto_segments.append(
            {
                "name": display_name[:40],
                "start_bar": s_bar,
                "end_bar": e_bar,
                "start_offset_beats": off_beats,
                "transition_bars": 0,
            }
        )
    if auto_segments:
        score = replace(score, metadata={**score.metadata, "segments": auto_segments})

    score.validate()
    statistics = {
        "parts": 1,
        "staves": ["P1:1"],
        "measures": len(score.measures),
        "notes": len(score.notes),
        "rests": len(score.rests),
        "chords": len(score.chords),
        "lyrics": len(lyrics),
        "playback_bars": len(playback_order),
        "duration_beats": score.total_beats,
        "octave_fixed_count": octave_fixed_count,
        "octave_pending_count": sum(1 for r in octave_fix_records if not r.get("applied")),
        "pickup_pending_count": len(pickup_candidates_pending),
    }
    return ScoreRecognitionResult(
        status=RecognitionStatus.OK,
        source_path=Path(image_path) if image_path else xml_file,
        source_type="jianpu",
        engine=DOLCE_JIANPU_ENGINE,
        engine_version=version,
        song_score=score,
        mxl_path=None,
        prepared_images=(),
        warnings=tuple(warnings),
        metadata={
            "header": {
                "key": key,
                "time_signature": str(time_sig),
                "tempo": tempo,
                "title": title,
            },
            "segments": auto_segments,
            "playback_order": playback_order,
        },
        statistics=statistics,
        manual_review_required=bool(warnings),
    )


def recognize_jianpu_with_dolce(
    image: str | Path,
    *,
    work_dir: str | Path | None = None,
    title: str | None = None,
    timeout: float = 60.0,
    base_octave: int = 4,
) -> Any:
    """Run local ``dolce omr`` CLI on ``image`` and return ``ScoreRecognitionResult``."""
    path = Path(image)
    if not path.is_file():
        raise DolceJianpuError(f"image not found: {path}")

    binary = find_dolce_binary()
    if binary is None:
        raise DolceJianpuError("dolce CLI binary not found")

    version = _dolce_version(binary)
    if work_dir is not None:
        out_dir = Path(work_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_xml = out_dir / "dolce_omr.musicxml"
        tmp_ctx = None
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="dolce_omr_")
        out_xml = Path(tmp_ctx.name) / "dolce_omr.musicxml"

    try:
        proc = subprocess.run(
            [
                str(binary),
                "omr",
                str(path),
                "--kind=jianpu",
                "-f",
                "musicxml",
                "-o",
                str(out_xml),
            ],
            cwd=str(binary.parent),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0 or not out_xml.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[:300]
            raise DolceJianpuError(f"dolce omr failed (rc={proc.returncode}): {detail}")
        dolce_svg = render_dolce_jianpu_svg(out_xml, binary=binary, timeout=timeout)
        return build_score_from_dolce_musicxml(
            out_xml,
            image_path=path,
            title_override=title,
            version=version,
            dolce_svg=dolce_svg,
            base_octave=base_octave,
        )
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()
