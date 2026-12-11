"""Gemini Vision OMR for printed and photographed jianpu (numbered notation).

Uses Google AI Studio's Gemini API (configured via ``GEMINI_API_KEY`` in
``.env`` or the process environment) to transcribe an entire jianpu score in a
single multimodal request, then runs deterministic music-theory validation,
cross-bar/cross-line tie merging, chord-grid construction, and repeat/volta
unrolling.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from backend.config.env import get_gemini_api_key, get_gemini_omr_model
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
from backend.omr.jianpu_recognition import (
    DEFAULT_BASE_OCTAVE,
    DEFAULT_TEMPO,
    DEFAULT_TIME_SIGNATURE,
    MAJOR_STEPS,
    _midi_for,
)

GEMINI_JIANPU_ENGINE = "gemini_jianpu"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_JIANPU_PROMPT = """你是一位精通简谱（数字简谱）和钢琴编曲的乐谱识别专家。请仔细阅读这张简谱图片（若同时附带了放大的上半页/下半页局部图，请结合局部大图核对每一个细节），从第一小节到最后一小节逐小节精确转录为严格 JSON。

必须严格遵守以下简谱规则：
1. **调号、拍号与速度**：
   - `key`：例如 `"A major"`、`"C major"`、`"G major"`、`"F major"`、`"Bb major"`。
   - `time_signature`：例如 `"4/4"`、`"3/4"`、`"6/8"`。
   - `tempo`：数字（如 `66`），若未标明默认 `80`。
2. **音符与休止符（逐小节顺序输出）**：
   - `degree`：`1`..`7` 表示音高，`0` 表示休止符。
   - `octave`：`0` 表示中音（无点），`1` 表示上方1个高音点，`2` 表示上方2个高音点，`-1` 表示下方1个低音点，`-2` 表示下方2个低音点。请极其仔细核对每个数字上方/下方的高低音点！
   - `duration`：以四分音符为 1 拍的拍数（0条下划线=1.0；1条下划线八分音符=0.5；**2条下划线十六分音符=0.25**；附点四分=1.5；附点八分=0.75；二分音符 `X -`=2.0；附点二分 `X - -`=3.0；全音符 `X - - -`=4.0）。**严禁把音符后面的增时线 `-` 识别成 `degree: 0` 休止符！只有印刷为数字 `0` 时才是休止符，`-` 必须直接累加到前一个音符的 `duration` 上（例如 `1 - - -` 只能输出 1 个 `duration: 4.0` 的音符）！** 特别留意密集的 2 条下划线（十六分音符 0.25 拍），不要全都当成 0.5 拍。
   - `tied_to_next`：只要**任意两个相邻的同音高音符**（无论在**同一小节内部**还是**跨小节/跨行**）上方有一条短弧线连接（即使数字上方带有高音点，短弧线也会画在高音点上方，例如 `5̇ ⌒ 5̇`、`2̇ ⌒ | 2̇`、`6 ⌒ 6`），前一个音符必须设为 `true`（合并成一个延音长音），否则 `false`。只有**不同音高**之间的弧线才是圆滑线，不要设为 `true`。
3. **小节线、弱起小节与拍数对齐**：
   - 完整小节内所有音符/休止符的 `duration` 之和必须严格等于拍号拍数（例如 4/4 拍 = 4.0，特别留意密集的十六分音符 0.25 拍不要漏掉减时线）。
   - **弱起小节必须独立成小节**：如段落开头或前反复记号 `||:` 前面的不完整小节（例如只有 `5 4` 共 1 拍），必须单独作为一小节输出，绝对不要合并进 `||:` 后面的第一小节，也不要吞掉下一小节的末尾音符！
4. **和弦、歌词与反复跳跃记号**：
   - `chords`：该小节上方印刷的和弦（如 `[{"symbol": "A", "beat_offset": 0.0}, {"symbol": "E/G#", "beat_offset": 2.0}]`）。
   - `section`：若本小节上方/左侧有段落标记（如 `"Intro"`、`"Verse"`、`"Chorus"`、`"Bridge"`、`"间奏1"`、`"间奏2"`），填写段落名，否则 `null`。
   - `repeat_start`：小节左端有前反复记号 `||:` 时为 `true`。
   - `repeat_end`：小节右端有后反复记号 `:||` 时为 `true`。
   - `volta`：跳房子记号，如 `1`（表示 `|1.`）、`2`（表示 `|2.`），无则为 `null`。
   - `nav_marker`：跳转或记号文字，如 `"D.C. al Coda"`、`"To Chorus"`、`"Segno"`、`"Coda"` 等，无则为 `null`。
   - `lyrics`：本小节下方的中文歌词文本。若只有一段歌词，填字符串（无则 `""`）；若有**多段歌词竖排**（如第1段、第2段、第3段），请按从上到下的顺序输出字符串数组（如 `["平安夜，", "平安夜，", "平安夜，"]`）。
   - 调号补充：`B♭调` / `1=B♭` 请统一输出为 `"Bb major"`，`E♭调` 输出为 `"Eb major"`。

请只输出纯 JSON 对象，不要包含任何解释或 Markdown 代码块，格式如下：
{
  "title": "曲名",
  "key": "A major",
  "time_signature": "4/4",
  "tempo": 66,
  "bars": [
    {
      "bar_number": 1,
      "section": "Intro",
      "chords": [{"symbol": "A", "beat_offset": 0.0}],
      "lyrics": "",
      "repeat_start": false,
      "repeat_end": false,
      "volta": null,
      "nav_marker": null,
      "notes": [
        {"degree": 3, "octave": 1, "duration": 0.5, "tied_to_next": false}
      ]
    }
  ]
}"""


class GeminiJianpuError(RuntimeError):
    """Raised when Gemini Vision OMR cannot produce a usable score."""


def _parse_time_signature(raw: Any) -> TimeSignature:
    text = str(raw or "4/4").strip()
    match = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if match:
        try:
            return TimeSignature(int(match.group(1)), int(match.group(2)))
        except ValueError:
            pass
    return DEFAULT_TIME_SIGNATURE


def _parse_key(raw: Any) -> str:
    text = str(raw or "C major").strip()
    match = re.match(r"^\s*([A-Ga-g])\s*([#♯b♭]?)\s*(major|minor|maj|min|m)?\s*$", text, re.I)
    if match:
        letter, acc, mode = match.groups()
        acc = {"♯": "#", "♭": "b"}.get(acc or "", acc or "")
        if mode and mode.lower() in {"minor", "min", "m"}:
            return f"{letter.upper()}{acc} minor"
        return f"{letter.upper()}{acc} major"
    try:
        parse_key_name(text)
        return text
    except ValueError:
        return "C major"


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise GeminiJianpuError("Gemini response did not contain a JSON object")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise GeminiJianpuError(f"Gemini returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("bars"), list):
        raise GeminiJianpuError("Gemini JSON missing 'bars' list")
    return data


def unroll_repeat_bars(bars: list[dict[str, Any]]) -> list[int]:
    """Expand repeat barlines (||: ... :||), 1st/2nd endings, and D.C./To Chorus."""
    if not bars:
        return []
    total = len(bars)
    bar_map = {idx + 1: item for idx, item in enumerate(bars)}
    order: list[int] = []
    pos = 1
    repeat_anchor = 1
    repeat_done: set[int] = set()
    dc_taken = False
    coda_jump_done = False
    section_bars: dict[str, int] = {}
    coda_bar: int | None = None
    segno_bar: int | None = None

    for idx, item in enumerate(bars, start=1):
        sec = str(item.get("section") or "").strip().lower()
        if sec and sec not in section_bars:
            section_bars[sec] = idx
        nav = str(item.get("nav_marker") or "").strip().lower()
        if "segno" in nav and segno_bar is None:
            segno_bar = idx
        if "coda" in nav and "al coda" not in nav and "to coda" not in nav and coda_bar is None:
            coda_bar = idx

    # Track which volta-1 bar belongs to which repeat_end loop
    volta_loop_end: dict[int, int] = {}
    active_v1: int | None = None
    for idx, item in enumerate(bars, start=1):
        if item.get("volta") == 1 and active_v1 is None:
            active_v1 = idx
        if active_v1 is not None:
            volta_loop_end[idx] = active_v1
            if item.get("repeat_end"):
                active_v1 = None

    max_steps = max(20, total * 4)
    steps = 0
    while 1 <= pos <= total and steps < max_steps:
        steps += 1
        item = bar_map[pos]
        if item.get("repeat_start"):
            repeat_anchor = pos
        volta = item.get("volta")

        # Skip volta 1 only when its own loop has already been repeated
        if isinstance(volta, int) and volta == 1:
            loop_key = volta_loop_end.get(pos, repeat_anchor)
            if loop_key in repeat_done:
                pos += 1
                continue

        order.append(pos)
        nav = str(item.get("nav_marker") or "").strip().lower()

        if item.get("repeat_end"):
            loop_key = volta_loop_end.get(pos, repeat_anchor)
            if loop_key not in repeat_done:
                repeat_done.add(loop_key)
                pos = repeat_anchor
                continue

        if "to coda" in nav and dc_taken and coda_bar and not coda_jump_done:
            coda_jump_done = True
            pos = coda_bar
            continue

        if ("d.c." in nav or "dc" in nav) and not dc_taken:
            dc_taken = True
            pos = section_bars.get("verse", 1)
            continue

        if ("d.s." in nav or "ds" in nav) and not dc_taken and segno_bar:
            dc_taken = True
            pos = segno_bar
            continue

        if "to chorus" in nav and not dc_taken and "chorus" in section_bars:
            dc_taken = True
            pos = section_bars["chorus"]
            continue

        pos += 1
    return order


def _apply_cv_tie_arcs(
    image_path: str | Path | None,
    measures: list[Measure],
    raw_notes: list[MusicNote],
    note_tie_flags: list[bool],
) -> None:
    """Use OpenCV pixel arc detection to catch intra-bar & cross-bar tie arcs missed by VLM."""
    if not image_path or not raw_notes:
        return
    path = Path(image_path)
    if not path.is_file():
        return
    try:
        import cv2
        from backend.omr.jianpu_recognition import JianpuLayout, _has_tie_arc

        image_bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image_bgr is None:
            return
        layout = JianpuLayout.from_image(image_bgr, reader=None)
    except Exception:
        return

    cv_bars: list[tuple[Any, Any, list[Any]]] = []
    for sys_item in layout.systems:
        for sp in sys_item.spans:
            ds = sorted(
                [d for d in sys_item.digits if sp.x0 - 1 < d.cx < sp.x1],
                key=lambda item: item.cx,
            )
            cv_bars.append((sys_item, sp, ds))

    if len(cv_bars) < len(measures):
        return

    # Map each raw_note index to its measure index (0-based)
    note_to_bar: list[int] = []
    m_idx = 0
    for note in raw_notes:
        while m_idx + 1 < len(measures) and note.start_beat >= measures[m_idx].end_beat - 1e-4:
            m_idx += 1
        note_to_bar.append(m_idx)

    # Group raw_note indices by measure
    bar_note_indices: dict[int, list[int]] = {}
    for g_idx, b_idx in enumerate(note_to_bar):
        bar_note_indices.setdefault(b_idx, []).append(g_idx)

    # Offset if printed score has extra/fewer bars; align 1:1 when bar counts match
    offset = 0 if len(cv_bars) == len(measures) else 0
    for b_idx, g_indices in bar_note_indices.items():
        cv_idx = b_idx + offset
        if cv_idx >= len(cv_bars):
            break
        sys_item, sp, ds = cv_bars[cv_idx]
        # Intra-bar consecutive same-pitch notes (when CV digit count matches bar notes)
        if len(ds) == len(g_indices):
            for local_i in range(len(g_indices) - 1):
                g1, g2 = g_indices[local_i], g_indices[local_i + 1]
                if note_tie_flags[g1]:
                    continue
                if raw_notes[g1].pitch != raw_notes[g2].pitch:
                    continue
                if abs(raw_notes[g1].end_beat - raw_notes[g2].start_beat) > 1e-4:
                    continue
                if _has_tie_arc(
                    image_bgr,
                    barline_x=(ds[local_i].cx + ds[local_i + 1].cx) / 2.0,
                    digit_top=min(ds[local_i].y, ds[local_i + 1].y),
                    bar_height=sys_item.bar_height,
                ):
                    note_tie_flags[g1] = True

        # Cross-barline tie between last note of bar b_idx and first note of bar b_idx + 1
        next_indices = bar_note_indices.get(b_idx + 1)
        if next_indices and ds:
            g_last = g_indices[-1]
            g_next = next_indices[0]
            if (
                not note_tie_flags[g_last]
                and raw_notes[g_last].pitch == raw_notes[g_next].pitch
                and abs(raw_notes[g_last].end_beat - raw_notes[g_next].start_beat) <= 1e-4
                and _has_tie_arc(
                    image_bgr,
                    barline_x=sp.x1,
                    digit_top=ds[-1].y,
                    bar_height=sys_item.bar_height,
                )
            ):
                note_tie_flags[g_last] = True


def build_score_from_gemini_payload(
    payload: dict[str, Any],
    *,
    image_path: str | Path | None = None,
    title_override: str | None = None,
    base_octave: int = DEFAULT_BASE_OCTAVE,
    model_name: str = "gemini-2.5-flash",
) -> Any:
    """Convert structured Gemini JSON payload into a ``ScoreRecognitionResult``."""
    from backend.omr.recognition import RecognitionStatus, ScoreRecognitionResult

    raw_bars = payload.get("bars") or []
    if not raw_bars:
        raise GeminiJianpuError("Gemini returned 0 bars")

    title = str(title_override or payload.get("title") or "").strip()
    if not title and image_path is not None:
        title = Path(image_path).stem
    title = title or "Jianpu transcription"

    key = _parse_key(payload.get("key"))
    tonic_pc, mode = parse_key_name(key)
    if mode != "major":
        key = f"{key.split()[0]} major"
        tonic_pc, mode = parse_key_name(key)

    time_sig = _parse_time_signature(payload.get("time_signature"))
    bar_beats = time_sig.bar_beats
    try:
        tempo = float(payload.get("tempo") or DEFAULT_TEMPO)
        if not 30.0 <= tempo <= 240.0:
            tempo = DEFAULT_TEMPO
    except (TypeError, ValueError):
        tempo = DEFAULT_TEMPO

    warnings: list[str] = []
    measures: list[Measure] = []
    raw_notes: list[MusicNote] = []
    note_tie_flags: list[bool] = []
    rests: list[Rest] = []
    lyrics: list[dict[str, Any]] = []
    structure_markers: list[dict[str, Any]] = []
    section_hits: list[tuple[int, str]] = []
    pickup_bars: list[dict[str, Any]] = []
    printed_chords: list[tuple[int, float, float, str, int, str, int | None, int]] = []

    start_beat = 0.0
    total_bars = len(raw_bars)

    for idx, bar_obj in enumerate(raw_bars, start=1):
        if not isinstance(bar_obj, dict):
            continue
        raw_events = bar_obj.get("notes") or []
        events: list[tuple[int, int, float, bool]] = []
        for ev in raw_events:
            if not isinstance(ev, dict):
                continue
            try:
                degree = int(ev.get("degree", 0))
                octave = int(ev.get("octave", 0))
                dur = float(ev.get("duration", 0.0))
            except (TypeError, ValueError):
                continue
            if not 0 <= degree <= 7 or dur <= 0:
                continue
            octave = max(-2, min(2, octave))
            tied_to_next = bool(ev.get("tied_to_next", False))
            events.append((degree, octave, dur, tied_to_next))

        if not events:
            rests.append(
                Rest(
                    start_beat=start_beat,
                    duration=bar_beats,
                    part_id="P1",
                    staff_id=1,
                    voice_id=1,
                )
            )
            measures.append(Measure(measure_number=idx, start_beat=start_beat, duration=bar_beats))
            start_beat += bar_beats
            continue

        total_dur = sum(item[2] for item in events)
        is_final_bar = idx == total_bars
        is_clean_pickup = (
            not is_final_bar
            and (idx == 1 or len(events) >= 2)
            and 0.25 <= total_dur <= bar_beats - 0.5 + 1e-6
            and abs(total_dur * 2.0 - round(total_dur * 2.0)) <= 1e-4
        )
        actual_bar_dur = float(total_dur) if is_clean_pickup else bar_beats
        if is_clean_pickup:
            pickup_bars.append({"bar": idx, "beats": round(actual_bar_dur, 4)})
        elif abs(total_dur - bar_beats) > 0.05:
            warnings.append(
                f"bar {idx}: Gemini durations summed to {total_dur:g} beats; normalized to {bar_beats:g}"
            )

        scale_factor = (
            actual_bar_dur / total_dur
            if (not is_clean_pickup and total_dur > 0 and abs(total_dur - actual_bar_dur) > 1e-4)
            else 1.0
        )

        cursor = start_beat
        bar_notes: list[MusicNote] = []
        for ev_idx, (degree, octave, dur, tied_to_next) in enumerate(events):
            scaled_dur = dur * scale_factor
            if ev_idx == len(events) - 1:
                scaled_dur = max(0.05, start_beat + actual_bar_dur - cursor)
            if degree == 0:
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
                midi = max(0, min(127, _midi_for(str(degree), octave, tonic_pc, base_octave)))
                note = MusicNote(
                    pitch=midi,
                    start_beat=cursor,
                    duration=scaled_dur,
                    velocity=80,
                    voice=VOICE_RIGHT,
                    part_id="P1",
                    staff_id=1,
                    voice_id=1,
                )
                bar_notes.append(note)
                raw_notes.append(note)
                note_tie_flags.append(tied_to_next)
            cursor += scaled_dur

        measures.append(
            Measure(
                measure_number=idx,
                start_beat=start_beat,
                duration=actual_bar_dur,
                notes=tuple(bar_notes),
            )
        )

        # Chords in this bar
        raw_chords = bar_obj.get("chords") or []
        valid_chords: list[tuple[float, str, int, str, int | None, int]] = []
        for c_obj in raw_chords:
            if isinstance(c_obj, str):
                sym, beat_off = c_obj.strip(), 0.0
            elif isinstance(c_obj, dict):
                sym = str(c_obj.get("symbol") or "").strip()
                try:
                    beat_off = float(c_obj.get("beat_offset", 0.0))
                except (TypeError, ValueError):
                    beat_off = 0.0
            else:
                continue
            if not sym:
                continue
            try:
                spec, bass_pc, inv = parse_chord_symbol(sym)
            except ValueError:
                continue
            beat_off = max(0.0, min(max(0.0, actual_bar_dur - 0.25), beat_off))
            valid_chords.append((beat_off, spec.symbol, spec.root_pc, spec.quality, bass_pc, inv))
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
                (idx, start_beat + local_start, dur_c, sym, root_pc, quality, bass_pc, inv)
            )

        raw_lyr = bar_obj.get("lyrics")
        if isinstance(raw_lyr, list):
            for l_idx, item in enumerate(raw_lyr):
                txt = str(item or "").strip()
                if txt:
                    lyrics.append({"bar": idx, "text": txt, "confidence": 0.99, "line": l_idx})
        else:
            lyr = str(raw_lyr or "").strip()
            if lyr:
                lines = [part.strip() for part in lyr.splitlines() if part.strip()]
                if len(lines) > 1:
                    for l_idx, txt in enumerate(lines):
                        lyrics.append({"bar": idx, "text": txt, "confidence": 0.99, "line": l_idx})
                else:
                    lyrics.append({"bar": idx, "text": lyr, "confidence": 0.99, "line": 0})

        sec_name = str(bar_obj.get("section") or "").strip("【】 ")
        if sec_name:
            section_hits.append((idx, sec_name))
            structure_markers.append({"bar": idx, "kind": "section", "label": sec_name})

        nav = str(bar_obj.get("nav_marker") or "").strip()
        if nav:
            structure_markers.append({"bar": idx, "kind": "navigation", "label": nav})
        if bar_obj.get("repeat_start"):
            structure_markers.append({"bar": idx, "kind": "repeat_start", "label": "||:"})
        if bar_obj.get("repeat_end"):
            structure_markers.append({"bar": idx, "kind": "repeat_end", "label": ":||"})
        if bar_obj.get("volta") is not None:
            structure_markers.append(
                {"bar": idx, "kind": "volta", "label": f"|{bar_obj['volta']}."}
            )

        start_beat += actual_bar_dur

    if not raw_notes:
        raise GeminiJianpuError("Gemini returned no playable notes")

    _apply_cv_tie_arcs(image_path, measures, raw_notes, note_tie_flags)

    # Merge cross-bar/cross-line ties explicitly flagged by Gemini or OpenCV pixel check
    merged_notes: list[MusicNote] = []
    tied_count = 0
    pending_tie = False
    for note, tie_next in zip(raw_notes, note_tie_flags):
        if (
            pending_tie
            and merged_notes
            and merged_notes[-1].pitch == note.pitch
            and abs(merged_notes[-1].end_beat - note.start_beat) < 1e-4
        ):
            prev = merged_notes[-1]
            merged_notes[-1] = replace(prev, duration=note.end_beat - prev.start_beat)
            tied_count += 1
        else:
            merged_notes.append(note)
        pending_tie = tie_next or (note.duration >= bar_beats - 1e-4 and abs(note.start_beat % bar_beats) < 1e-4)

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
    playback_order = unroll_repeat_bars(raw_bars)
    digest = hashlib.sha1(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    score = SongScore(
        song_id=f"gemini-{digest}",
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
            "engine": GEMINI_JIANPU_ENGINE,
            "model": model_name,
            "base_octave": base_octave,
            "tied_notes": tied_count,
            "pickup_bars": pickup_bars,
            "chord_grid": chord_grid,
            "printed_chord_count": sum(1 for ev in chord_events if ev.source is ChordSource.PRINTED),
            "lyrics": lyrics,
            "structure_markers": structure_markers,
            "playback_order": playback_order,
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
    bar_to_section: dict[int, str] = {}
    seen_sec_bars: set[int] = set()
    dedup_secs: list[tuple[int, str]] = []
    for b_idx, s_name in sorted(section_hits, key=lambda x: x[0]):
        if b_idx not in seen_sec_bars:
            seen_sec_bars.add(b_idx)
            dedup_secs.append((b_idx, s_name))
    for i, (s_bar, s_name) in enumerate(dedup_secs):
        e_bar = (dedup_secs[i + 1][0] - 1) if i + 1 < len(dedup_secs) else len(measures)
        e_bar = max(s_bar, min(len(measures), e_bar))
        for b in range(s_bar, e_bar + 1):
            bar_to_section[b] = s_name[:40]

    # Walk playback_order to extract logical section appearances (including repeats/jumps)
    logical_runs: list[tuple[str, int, int]] = []
    if playback_order and bar_to_section:
        cur_name = bar_to_section.get(playback_order[0], "")
        cur_bars: list[int] = [playback_order[0]] if cur_name else []
        for b in playback_order[1:]:
            b_name = bar_to_section.get(b, cur_name)
            if b_name != cur_name or (cur_bars and b < cur_bars[-1] and b_name == cur_name):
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
    }
    return ScoreRecognitionResult(
        status=RecognitionStatus.OK,
        source_path=Path(image_path) if image_path else Path(f"{title}.json"),
        source_type="jianpu",
        engine=GEMINI_JIANPU_ENGINE,
        engine_version=model_name,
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


_FALLBACK_MODELS = (
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-3.5-flash-lite",
    "gemini-2.0-flash",
)
_TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
_MODEL_UNAVAILABLE_CODES = frozenset({404})


def _candidate_models(primary_model: str) -> list[str]:
    models = [primary_model.strip()] if primary_model.strip() else []
    for candidate in _FALLBACK_MODELS:
        if candidate not in models:
            models.append(candidate)
    return models


def _build_image_parts(path: Path, mime_type: str) -> tuple[list[dict[str, Any]], bool]:
    """Return full-page image plus overlapping top/bottom crops for tall scores."""
    raw_bytes = path.read_bytes()
    parts: list[dict[str, Any]] = [
        {"inlineData": {"mimeType": mime_type, "data": base64.b64encode(raw_bytes).decode("ascii")}}
    ]
    try:
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(raw_bytes)) as img:
            w, h = img.size
            if h >= 700 and w >= 400:
                rgb = img.convert("RGB")
                strips = (
                    ((0.00, 0.31), (0.25, 0.56), (0.50, 0.81), (0.74, 1.00))
                    if h >= 1100
                    else ((0.0, 0.56), (0.44, 1.0))
                )
                for y0_frac, y1_frac in strips:
                    crop = rgb.crop((0, int(h * y0_frac), w, int(h * y1_frac)))
                    if crop.height < 750:
                        scale = 2.0
                        crop = crop.resize(
                            (int(crop.width * scale), int(crop.height * scale)),
                            Image.Resampling.BICUBIC,
                        )
                    buf = BytesIO()
                    crop.save(buf, format="JPEG", quality=92)
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": "image/jpeg",
                                "data": base64.b64encode(buf.getvalue()).decode("ascii"),
                            }
                        }
                    )
                return parts, True
    except Exception:
        pass
    return parts, False


def _find_suspect_bars(payload: dict[str, Any]) -> list[int]:
    """Identify bars with beat-sum mismatches, swallowed pickups, or sustain-dashes misread as rests."""
    raw_bars = payload.get("bars") or []
    if not raw_bars:
        return []
    bar_beats = _parse_time_signature(payload.get("time_signature")).bar_beats
    total_bars = len(raw_bars)
    suspects: list[int] = []
    for idx, bar_obj in enumerate(raw_bars, start=1):
        if not isinstance(bar_obj, dict):
            continue
        notes = bar_obj.get("notes") or []
        durs = [
            float(n.get("duration", 0.0))
            for n in notes
            if isinstance(n, dict) and float(n.get("duration", 0.0)) > 0
        ]
        total_dur = sum(durs)
        if not durs:
            if bar_obj.get("lyrics") or bar_obj.get("chords"):
                suspects.append(idx)
            continue
        # Detect `- - -` sustain dashes mistakenly emitted as 1-beat rests after a pitched note
        has_pitched = any(int(n.get("degree", 0)) > 0 for n in notes if isinstance(n, dict))
        trailing_1beat_rests = sum(
            1
            for n in notes
            if isinstance(n, dict) and int(n.get("degree", 0)) == 0 and abs(float(n.get("duration", 0.0)) - 1.0) < 1e-4
        )
        if has_pitched and trailing_1beat_rests >= 2:
            suspects.append(idx)
            continue
        is_final = idx == total_bars
        is_repeat_start = bool(bar_obj.get("repeat_start"))
        is_clean_pickup = (
            not is_final
            and not is_repeat_start
            and (idx == 1 or len(durs) >= 2)
            and 0.25 <= total_dur <= bar_beats - 0.5 + 1e-6
            and abs(total_dur * 2.0 - round(total_dur * 2.0)) <= 1e-4
        )
        if not is_clean_pickup and abs(total_dur - bar_beats) > 0.05:
            suspects.append(idx)
    return suspects


def _repair_suspect_bars(
    client: httpx.Client,
    endpoint: str,
    resolved_key: str,
    image_parts: list[dict[str, Any]],
    payload: dict[str, Any],
    suspect_bars: list[int],
) -> dict[str, Any]:
    """Run a single targeted repair pass for suspect bars with beat-sum or pickup anomalies."""
    raw_bars = payload.get("bars") or []
    excerpt = [b for i, b in enumerate(raw_bars, start=1) if i in suspect_bars]
    repair_prompt = (
        f"以下小节在初版识别中存在拍数不合拍或弱起小节合并问题（小节号：{suspect_bars}）。"
        "请对照附带的简谱局部放大图，只重新仔细核对并输出这些小节（若某小节把 ||: 前的弱起小节合并进去了，请拆分成两个小节，保持 bar_number 对应关系）。"
        f"\n初版对应小节 JSON：\n{json.dumps(excerpt, ensure_ascii=False)}\n"
        '请只输出 JSON：{"replacements": [{"target_bar_number": 10, "bars": [...]}]}'
    )
    body = {
        "contents": [{"parts": [{"text": repair_prompt}, *image_parts]}],
        "generationConfig": {"temperature": 0.05, "responseMimeType": "application/json"},
    }
    try:
        resp = client.post(
            endpoint,
            headers={"Content-Type": "application/json", "x-goog-api-key": resolved_key},
            json=body,
        )
        if resp.status_code >= 400:
            return payload
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return payload
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        raw_text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        text = raw_text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        start, end = text.find("{"), text.rfind("}")
        repaired = json.loads(text[start : end + 1]) if start >= 0 and end > start else json.loads(text)
        replacements = repaired.get("replacements")
        if not isinstance(replacements, list):
            return payload
        rep_map: dict[int, list[dict[str, Any]]] = {}
        for item in replacements:
            if isinstance(item, dict) and isinstance(item.get("bars"), list) and item.get("bars"):
                try:
                    t_num = int(item["target_bar_number"])
                except (KeyError, TypeError, ValueError):
                    continue
                rep_map[t_num] = [b for b in item["bars"] if isinstance(b, dict)]
        if not rep_map:
            return payload
        new_bars: list[dict[str, Any]] = []
        for idx, b in enumerate(raw_bars, start=1):
            if idx in rep_map:
                new_bars.extend(rep_map[idx])
            else:
                new_bars.append(b)
        return {**payload, "bars": new_bars}
    except Exception:
        return payload


def recognize_jianpu_with_gemini(
    image: str | Path,
    *,
    work_dir: str | Path | None = None,
    api_key: str | None = None,
    model: str | None = None,
    title: str | None = None,
    base_octave: int = DEFAULT_BASE_OCTAVE,
    timeout: float = 90.0,
) -> Any:
    """Call Google AI Studio Gemini Vision API with retry and model fallback."""
    import time

    del work_dir
    path = Path(image)
    if not path.is_file():
        raise GeminiJianpuError(f"image not found: {path}")

    resolved_key = (api_key or get_gemini_api_key()).strip()
    if not resolved_key:
        raise GeminiJianpuError("GEMINI_API_KEY is not configured")
    primary_model = (model or get_gemini_omr_model()).strip()

    mime_type, _ = mimetypes.guess_type(str(path))
    if not mime_type or not mime_type.startswith("image/"):
        mime_type = "image/jpeg"
    image_parts, has_zoom_crops = _build_image_parts(path, mime_type)

    request_body = {
        "contents": [
            {
                "parts": [
                    {"text": _JIANPU_PROMPT},
                    *image_parts,
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    last_error: Exception | None = None
    with httpx.Client(timeout=timeout) as client:
        for model_name in _candidate_models(primary_model):
            endpoint = f"{GEMINI_API_BASE}/{model_name}:generateContent"
            for attempt in range(2):
                try:
                    resp = client.post(
                        endpoint,
                        headers={"Content-Type": "application/json", "x-goog-api-key": resolved_key},
                        json=request_body,
                    )
                except httpx.HTTPError as exc:
                    last_error = GeminiJianpuError(f"Gemini API request failed ({model_name}): {exc}")
                    if attempt == 0:
                        time.sleep(1.0)
                    continue

                if resp.status_code in _TRANSIENT_HTTP_CODES:
                    detail = resp.text[:240]
                    last_error = GeminiJianpuError(
                        f"Gemini API HTTP {resp.status_code} ({model_name}): {detail}"
                    )
                    if attempt == 0:
                        time.sleep(1.5)
                    continue

                if resp.status_code in _MODEL_UNAVAILABLE_CODES:
                    detail = resp.text[:240]
                    last_error = GeminiJianpuError(
                        f"Gemini API HTTP {resp.status_code} ({model_name}): {detail}"
                    )
                    break

                if resp.status_code >= 400:
                    detail = resp.text[:300]
                    raise GeminiJianpuError(f"Gemini API HTTP {resp.status_code}: {detail}")

                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    last_error = GeminiJianpuError(f"Gemini API ({model_name}) returned no candidates")
                    break
                parts = ((candidates[0].get("content") or {}).get("parts")) or []
                raw_text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                payload = _extract_json_object(raw_text)
                if has_zoom_crops:
                    suspect_bars = _find_suspect_bars(payload)
                    if suspect_bars:
                        payload = _repair_suspect_bars(
                            client, endpoint, resolved_key, image_parts, payload, suspect_bars
                        )
                return build_score_from_gemini_payload(
                    payload,
                    image_path=path,
                    title_override=title,
                    base_octave=base_octave,
                    model_name=model_name,
                )

    assert last_error is not None
    raise last_error
