"""Musical Transition Engine (P0).

Replaces ad-hoc bar/punctuation heuristics with a deterministic decision engine
operating on the unified ``ScoreTimeline``:

1. ``detect_source_phrase_end``: 5-level priority resolution of the current
   phrase end without ever mistaking left-hand accompaniment for melody, and
   preserving ``TieState`` chains via ``SongScore.performance_notes()``.
2. ``analyze_target_entry``: separates target accompaniment start, pickup
   offset, vocal entry beat, and downbeat beat.
3. ``plan_transition``: produces a ``TransitionPlan`` for ``immediate`` or
   ``phrase_end`` strategies, guaranteeing no unintended melody overlap, no
   pickup truncation, and same-bar vs. next-bar placement.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from backend.models.arrangement_plan import ArrangementPlan
from backend.models.song_score import EPS, VOICE_RIGHT, MusicNote, SongScore
from backend.models.transition import (
    BridgeLengthChoice,
    LyricAlignment,
    SourcePhraseEnd,
    TargetEntry,
    TransitionPlan,
    TransitionStrategy,
)
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.timeline import BarPosition, ScoreTimeline

MIN_LEAD_BEATS = 0.12
REVERB_RELEASE_MARGIN_BEATS = 0.05


def _note_id(note: MusicNote, index: int) -> str:
    return (
        f"{note.part_id}:s{note.staff_id}:v{note.voice_id}:"
        f"p{note.pitch}@b{note.start_beat:.4f}#{index}"
    )


def extract_melody_notes(score: SongScore) -> tuple[MusicNote, ...]:
    """Return tie-merged melody notes, never mistaking left-hand accompaniment.

    Priority:
    1. Notes explicitly tagged ``role == "melody"``.
    2. If no notes carry explicit roles (e.g. an unarranged parsed score or a
       legacy revision), right-hand notes (``voice == VOICE_RIGHT``) excluding
       ``accompaniment`` / ``guide_fill`` / ``intro`` / ``outro`` / ``interlude``.
    """
    merged = score.performance_notes()
    explicit = tuple(
        note for note in merged if note.role == "melody" and note.voice == VOICE_RIGHT
    )
    if explicit:
        return explicit
    excluded_roles = {"accompaniment", "guide_fill", "intro", "outro", "interlude"}
    return tuple(
        note
        for note in merged
        if note.voice == VOICE_RIGHT and note.role not in excluded_roles
    )


def _pedal_release_after(score: SongScore, beat: float) -> float | None:
    releases: list[float] = []
    for track in score.tracks:
        for cc in track.control_changes:
            if cc.controller == 64 and cc.value < 64 and cc.beat >= beat - EPS:
                releases.append(cc.beat)
    return min(releases) if releases else None


def _last_melody_note_before(
    melody: Sequence[MusicNote],
    end_beat: float,
    *,
    start_beat: float = 0.0,
) -> tuple[str | None, float]:
    latest_id: str | None = None
    latest_end = start_beat
    for idx, note in enumerate(melody):
        if note.start_beat >= end_beat - EPS:
            continue
        if note.end_beat <= start_beat + EPS:
            continue
        if note.end_beat > latest_end + EPS:
            latest_end = note.end_beat
            latest_id = _note_id(note, idx)
    return latest_id, latest_end


def _parse_lyric_alignments(score: SongScore) -> tuple[LyricAlignment, ...]:
    raw = score.metadata.get("lyric_alignments") or ()
    items: list[LyricAlignment] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        if int(entry.get("line", 0)) != 0:
            continue
        try:
            items.append(
                LyricAlignment(
                    lyric_id=str(entry.get("lyric_id") or f"lyr-{idx + 1}"),
                    syllable=str(entry.get("syllable") or ""),
                    start_beat=float(entry["start_beat"]),
                    end_beat=float(entry["end_beat"]),
                    note_ids=tuple(str(n) for n in (entry.get("note_ids") or ())),
                    confidence=float(entry.get("confidence", 0.9)),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(sorted(items, key=lambda item: (item.start_beat, item.end_beat)))


def detect_source_phrase_end(
    score: SongScore,
    from_beat: float,
    *,
    timeline: ScoreTimeline | None = None,
    plan: ArrangementPlan | None = None,
    lyric_alignments: Sequence[LyricAlignment] | None = None,
) -> SourcePhraseEnd:
    """Resolve the current phrase end using the 5-level priority chain:

    1. Explicit ``LyricAlignment`` aligned with melody notes (ties preserved).
    2. Manual phrase end markers in ``score.metadata["phrase_boundaries"]``.
    3. ``ArrangementPlan`` phrase & cadence boundaries.
    4. Melody rests and long-note release (melody-role notes only).
    5. Current measure end fallback.
    """
    tl = timeline or score.timeline()
    beat = max(0.0, min(float(from_beat), tl.total_beats))
    melody = extract_melody_notes(score)
    alignments = (
        tuple(lyric_alignments)
        if lyric_alignments is not None
        else _parse_lyric_alignments(score)
    )

    # 1. Explicit word/syllable-to-note alignment
    if alignments:
        # Group into sentences by punctuation if syllable ends a sentence, or
        # take the active/next alignment block ending at/after `beat`.
        active = next(
            (item for item in alignments if item.start_beat - EPS <= beat <= item.end_beat + EPS),
            None,
        )
        if active is not None:
            # Advance to the end of the current sentence if punctuation is present
            sentence_end = active.end_beat
            last_item = active
            start_idx = alignments.index(active)
            for nxt in alignments[start_idx:]:
                last_item = nxt
                sentence_end = max(sentence_end, nxt.end_beat)
                if any(ch in nxt.syllable for ch in ("，", ",", "。", ".", "！", "!", "？", "?", "；", ";")):
                    break
            note_id, note_rel = _last_melody_note_before(
                melody, sentence_end + EPS, start_beat=active.start_beat
            )
            release = max(sentence_end, note_rel)
            if last_item.note_ids:
                note_id = last_item.note_ids[-1]
            return SourcePhraseEnd(
                phrase_id=last_item.lyric_id,
                end_beat=release,
                last_melody_note_id=note_id,
                note_release_beat=release,
                pedal_release_beat=_pedal_release_after(score, release),
                cadence_type="lyric_sentence",
                confidence=last_item.confidence,
                source_priority="lyric_alignment",
                degraded_reason=None,
            )

    degrade_prefix = "未找到可靠歌词字词对齐，"

    # 2. Manual phrase end markers
    manual_phrases = score.metadata.get("phrase_boundaries") or ()
    for idx, marker in enumerate(manual_phrases):
        if not isinstance(marker, dict):
            continue
        try:
            p_start = float(marker.get("start_beat", 0.0))
            p_end = float(marker["end_beat"])
        except (KeyError, TypeError, ValueError):
            continue
        if p_start - EPS <= beat <= p_end + EPS:
            note_id, note_rel = _last_melody_note_before(melody, p_end + EPS, start_beat=p_start)
            release = max(p_end, note_rel) if note_rel > p_start else p_end
            return SourcePhraseEnd(
                phrase_id=str(marker.get("phrase_id") or f"manual-{idx + 1}"),
                end_beat=release,
                last_melody_note_id=note_id,
                note_release_beat=release,
                pedal_release_beat=_pedal_release_after(score, release),
                cadence_type=str(marker.get("cadence_type") or "manual"),
                confidence=float(marker.get("confidence", 0.92)),
                source_priority="manual_phrase",
                degraded_reason=f"{degrade_prefix}已回退至人工乐句结束标记",
            )

    # 3. ArrangementPlan phrase & cadence info
    resolved_plan = plan
    if resolved_plan is None and score.notes:
        try:
            resolved_plan = build_arrangement_plan(score)
        except Exception:  # noqa: BLE001 - fall back to melody rest / measure end
            resolved_plan = None
    if resolved_plan is not None and resolved_plan.phrases:
        for phrase in resolved_plan.phrases:
            if phrase.start_beat - EPS <= beat <= phrase.end_beat + EPS:
                note_id, note_rel = _last_melody_note_before(
                    melody, phrase.end_beat + EPS, start_beat=phrase.start_beat
                )
                release = (
                    note_rel
                    if note_rel > beat + EPS
                    else max(beat, note_rel) if note_rel > phrase.start_beat + EPS else phrase.end_beat
                )
                return SourcePhraseEnd(
                    phrase_id=f"plan-p{phrase.index}",
                    end_beat=release,
                    last_melody_note_id=note_id,
                    note_release_beat=release,
                    pedal_release_beat=_pedal_release_after(score, release),
                    cadence_type=phrase.cadence,
                    confidence=0.78,
                    source_priority="arrangement_plan",
                    degraded_reason=f"{degrade_prefix}已回退至编曲乐句与终止式分析",
                )

    # 4. Melody rest and long-note release (melody-role notes only)
    if melody:
        active_melody = [
            (idx, note)
            for idx, note in enumerate(melody)
            if note.start_beat - EPS <= beat < note.end_beat - EPS
        ]
        if active_melody:
            idx, last_note = max(active_melody, key=lambda pair: pair[1].end_beat)
            # Extend across consecutive melody notes until a rest >= 0.5 beat or bar end
            release = last_note.end_beat
            last_idx = idx
            for nxt_idx in range(idx + 1, len(melody)):
                nxt = melody[nxt_idx]
                if nxt.start_beat - release >= 0.5 - EPS:
                    break
                if nxt.end_beat > release:
                    release = nxt.end_beat
                    last_idx = nxt_idx
            return SourcePhraseEnd(
                phrase_id=f"melody-rest-{last_idx}",
                end_beat=release,
                last_melody_note_id=_note_id(melody[last_idx], last_idx),
                note_release_beat=release,
                pedal_release_beat=_pedal_release_after(score, release),
                cadence_type="melody_rest",
                confidence=0.68,
                source_priority="melody_rest",
                degraded_reason=f"{degrade_prefix}已回退至旋律休止与长音结束检测",
            )

    # 5. Current measure end fallback (prefer actual melody release in bar)
    bar_pos = tl.bar_at_beat(beat)
    note_id, bar_rel = _last_melody_note_before(
        melody, bar_pos.end_beat + EPS, start_beat=bar_pos.start_beat
    )
    fallback_end = max(beat, bar_rel) if bar_rel > bar_pos.start_beat + EPS else bar_pos.end_beat
    return SourcePhraseEnd(
        phrase_id=f"measure-{bar_pos.bar}",
        end_beat=fallback_end,
        last_melody_note_id=note_id,
        note_release_beat=fallback_end,
        pedal_release_beat=_pedal_release_after(score, fallback_end),
        cadence_type="bar_end",
        confidence=0.5,
        source_priority="measure_end",
        degraded_reason=f"{degrade_prefix}已回退至当前小节结束位置",
    )


def analyze_target_entry(
    score: SongScore,
    segment: dict[str, Any],
    *,
    timeline: ScoreTimeline | None = None,
    intro_offset_beats: float = 0.0,
) -> TargetEntry:
    """Analyze the target segment's pickup, vocal entry, preroll, and downbeat."""
    tl = timeline or score.timeline()
    seg_id = str(segment.get("name") or f"bar-{segment.get('start_bar', 1)}")
    start_bar = int(segment.get("start_bar", 1))
    # Map source bar into timeline bar if intro_offset_beats is already baked in
    bar_idx = min(max(1, start_bar), len(tl.bars))
    bar_pos = tl.bars[bar_idx - 1]
    bar_start = bar_pos.start_beat + intro_offset_beats

    explicit_offset = float(segment.get("start_offset_beats", 0.0) or 0.0)
    melody = extract_melody_notes(score)
    search_start = bar_start
    search_end = bar_start + bar_pos.duration
    first_melody = next(
        (
            note
            for note in melody
            if note.start_beat >= search_start - EPS and note.start_beat < search_end - EPS
        ),
        None,
    )

    if explicit_offset > EPS:
        pickup_offset = explicit_offset
        vocal_entry = bar_start + pickup_offset
        confidence = 0.95
    elif first_melody is not None and first_melody.start_beat > bar_start + EPS:
        pickup_offset = round(first_melody.start_beat - bar_start, 4)
        vocal_entry = first_melody.start_beat
        confidence = 0.88
    else:
        pickup_offset = 0.0
        vocal_entry = bar_start
        confidence = 0.92 if first_melody is not None else 0.75

    # Accompaniment preroll: when target starts with a pickup inside the bar
    # (pickup_offset > 0), accompaniment can either enter at the pickup or
    # provide a 1-beat / pickup-aligned preroll from the bar start.
    accompaniment_preroll = pickup_offset if pickup_offset > EPS else 0.0
    downbeat_beat = (
        bar_start + bar_pos.duration if pickup_offset > EPS else bar_start
    )

    return TargetEntry(
        segment_id=seg_id,
        bar_start_beat=round(bar_start, 6),
        pickup_offset_beats=round(pickup_offset, 6),
        vocal_entry_beat=round(vocal_entry, 6),
        accompaniment_preroll_beats=round(accompaniment_preroll, 6),
        downbeat_beat=round(downbeat_beat, 6),
        time_signature=str(bar_pos.time_signature),
        entry_confidence=confidence,
    )


def _next_bar_after(tl: ScoreTimeline, beat: float) -> BarPosition:
    bar_pos = tl.bar_at_beat(min(max(0.0, beat), tl.total_beats))
    if beat <= bar_pos.start_beat + EPS:
        return bar_pos
    if bar_pos.bar < len(tl.bars):
        return tl.bars[bar_pos.bar]
    return BarPosition(
        bar=bar_pos.bar + 1,
        start_beat=bar_pos.end_beat,
        duration=bar_pos.duration,
        time_signature=bar_pos.time_signature,
    )


def plan_transition(
    score: SongScore,
    *,
    request_id: str,
    source_segment_id: str,
    target_segment: dict[str, Any],
    requested_at_beat: float,
    strategy: TransitionStrategy = "phrase_end",
    bridge_choice: BridgeLengthChoice = "direct",
    timeline: ScoreTimeline | None = None,
    intro_offset_beats: float = 0.0,
    min_lead_beats: float = MIN_LEAD_BEATS,
) -> TransitionPlan:
    """Compute a complete, non-overlapping ``TransitionPlan``.

    Guarantees:
    - Source active melody notes are released before target audio starts.
    - Pickup notes are never truncated or started from a past position.
    - When the current bar cannot fit the target preroll/pickup after
      ``source_release_beat``, the entry advances to the next bar.
    """
    tl = timeline or score.timeline()
    from_beat = max(0.0, min(float(requested_at_beat), tl.total_beats))
    melody = extract_melody_notes(score)
    target_entry = analyze_target_entry(
        score,
        target_segment,
        timeline=tl,
        intro_offset_beats=intro_offset_beats,
    )

    if strategy == "immediate":
        # Release at the next feasible musical boundary without forcing a full
        # lyric sentence wait, while preserving any already-sounding melody note
        # if it finishes shortly, or stopping cleanly at the boundary.
        active = [
            (idx, note)
            for idx, note in enumerate(melody)
            if note.start_beat - EPS <= from_beat < note.end_beat - EPS
        ]
        if active:
            idx, note = max(active, key=lambda pair: pair[1].end_beat)
            source_end = SourcePhraseEnd(
                phrase_id=f"immediate-{idx}",
                end_beat=note.end_beat,
                last_melody_note_id=_note_id(note, idx),
                note_release_beat=note.end_beat,
                pedal_release_beat=_pedal_release_after(score, note.end_beat),
                cadence_type="immediate_note_release",
                confidence=0.9,
                source_priority="melody_rest",
                degraded_reason=None,
            )
            release_beat = note.end_beat
        else:
            bar_pos = tl.bar_at_beat(from_beat)
            source_end = SourcePhraseEnd(
                phrase_id=f"immediate-bar-{bar_pos.bar}",
                end_beat=from_beat,
                last_melody_note_id=None,
                note_release_beat=from_beat,
                pedal_release_beat=_pedal_release_after(score, from_beat),
                cadence_type="immediate_boundary",
                confidence=0.9,
                source_priority="measure_end",
                degraded_reason=None,
            )
            release_beat = from_beat
    else:
        source_end = detect_source_phrase_end(score, from_beat, timeline=tl)
        release_beat = max(from_beat, source_end.note_release_beat)

    # Determine bridge bars (independent of segment.transition_bars)
    bridge_enabled = bridge_choice != "direct"
    if bridge_choice == "auto":
        bridge_bars = 2 if source_end.cadence_type in ("PAC", "IAC", "lyric_sentence") else 1
    elif bridge_choice in ("1", "2", "4"):
        bridge_bars = int(bridge_choice)
    else:
        bridge_bars = 0

    pickup = target_entry.pickup_offset_beats
    # Find earliest feasible bar placement >= release_beat that accommodates
    # the pickup offset without truncating or starting in the past.
    candidate_bar = tl.bar_at_beat(min(release_beat, tl.total_beats))
    if bridge_enabled:
        # Bridge starts on the next clean barline after source release (or at
        # release_beat if already on a barline), runs full `bridge_bars`, and
        # hands over cleanly to target entry (absorbing pickup at bridge tail).
        bridge_start_bar = (
            candidate_bar
            if abs(release_beat - candidate_bar.start_beat) <= EPS
            else _next_bar_after(tl, release_beat)
        )
        source_stop_beat = bridge_start_bar.start_beat
        reason = (
            f"{'立即' if strategy == 'immediate' else '尾句结束后'}插入 "
            f"{bridge_bars} 小节钢琴间奏，并在末尾准确落入目标"
            f"{'弱起' if pickup > 0 else '正拍'}"
        )
    else:
        # Direct segue: try phrase's final bar if pickup fits without overlapping melody
        effective_bar = candidate_bar
        if (
            pickup > EPS
            and release_beat > EPS
            and abs(release_beat - candidate_bar.start_beat) <= EPS
        ):
            prev_bar = tl.bar_at_beat(max(0.0, release_beat - 0.01))
            prev_entry = prev_bar.start_beat + pickup
            has_melody_past = any(
                n.start_beat < release_beat - EPS and n.end_beat > prev_entry + EPS
                for n in melody
            )
            if (
                not has_melody_past
                and from_beat <= prev_entry - min_lead_beats + EPS
                and prev_entry < prev_bar.end_beat - EPS
            ):
                effective_bar = prev_bar
        candidate_entry = effective_bar.start_beat + pickup
        if (
            (effective_bar.bar < candidate_bar.bar or candidate_entry >= release_beat - EPS)
            and candidate_entry - from_beat >= min_lead_beats - EPS
            and candidate_entry < effective_bar.end_beat - EPS
        ):
            source_stop_beat = candidate_entry
            reason = (
                "句尾末尾小节余量充足，在对应弱起拍位前衔接目标弱起"
                if pickup > 0
                else "在当前边界自然接入目标正拍"
            )
        else:
            nxt = _next_bar_after(tl, max(release_beat, from_beat + min_lead_beats))
            source_stop_beat = nxt.start_beat + pickup
            reason = (
                "当前小节空间不足以容纳完整预备拍/弱起，顺延至下一小节对应位置"
                if pickup > 0
                else "等待当前乐句释放后，在下一小节强拍接入目标"
            )

    return TransitionPlan(
        request_id=request_id,
        source_segment_id=source_segment_id,
        target_segment_id=target_entry.segment_id,
        requested_at_beat=round(from_beat, 6),
        source_phrase_end_beat=round(source_end.end_beat, 6),
        source_release_beat=round(release_beat, 6),
        source_stop_beat=round(source_stop_beat, 6),
        target_audio_start_beat=round(target_entry.bar_start_beat, 6),
        target_vocal_entry_beat=round(target_entry.vocal_entry_beat, 6),
        transition_strategy=strategy,
        bridge_enabled=bridge_enabled,
        bridge_bars=bridge_bars,
        bridge_plan_id=f"bridge-{request_id}" if bridge_enabled else None,
        confidence=round(min(source_end.confidence, target_entry.entry_confidence), 4),
        reason=reason,
        degraded_reason=source_end.degraded_reason,
        source_phrase_end=source_end,
        target_entry=target_entry,
    )
