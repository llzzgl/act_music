"""Playback segment annotations, independent of score revisions.

Segments are deliberately *not* :class:`SongScore.sections`: the score's sections
must stay contiguous and cover the whole song, while a playback segment is an
arbitrary user bookmark.  They are stored per song in ``playback_segments`` and
use the score's :class:`ScoreTimeline`, so pickup measures and meter changes are
resolved against the actual measure windows.
"""

from __future__ import annotations

from typing import Any

from backend.models.song_score import SongScore
from backend.storage.db import Store

MAX_TRANSITION_BARS = 2


class SegmentError(ValueError):
    """Raised when a segment annotation is invalid."""


def normalize_segments(
    score: SongScore,
    raw_segments: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Validate user segments and add computed playback positions."""
    timeline = score.timeline()
    total_bars = len(timeline.bars)
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_segments):
        if not isinstance(raw, dict):
            raise SegmentError(f"segment {index + 1}: expected an object")
        name = str(raw.get("name") or f"段落 {index + 1}").strip()
        if not name:
            raise SegmentError(f"segment {index + 1}: name must not be empty")
        try:
            start_bar = int(raw.get("start_bar", 0))
            end_bar = int(raw.get("end_bar", 0))
            offset = float(raw.get("start_offset_beats", 0) or 0)
            transition = int(raw.get("transition_bars", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise SegmentError(f"segment {index + 1}: invalid number") from exc
        if start_bar < 1 or start_bar > total_bars:
            raise SegmentError(f"segment {index + 1}: start_bar must be 1..{total_bars}")
        if end_bar < start_bar or end_bar > total_bars:
            raise SegmentError(
                f"segment {index + 1}: end_bar must be {start_bar}..{total_bars}"
            )
        start_window = timeline.bars[start_bar - 1]
        if offset < 0 or offset >= start_window.duration - 1e-9:
            raise SegmentError(
                f"segment {index + 1}: start_offset_beats must be 0..{start_window.duration:g}"
            )
        if transition < 0 or transition > MAX_TRANSITION_BARS:
            raise SegmentError(
                f"segment {index + 1}: transition_bars must be 0..{MAX_TRANSITION_BARS}"
            )
        start_beat = start_window.start_beat + offset
        end_beat = timeline.bars[end_bar - 1].end_beat
        if start_beat >= end_beat - 1e-9:
            raise SegmentError(f"segment {index + 1}: start must be before end")
        lead_bar = max(1, start_bar - transition)
        play_from = timeline.bars[lead_bar - 1].start_beat if transition else start_beat
        intro_bars = max(0, int(getattr(score.arrangement, "intro_bars", 0) or 0))
        if intro_bars > 0 and start_bar + intro_bars <= total_bars:
            arr_start_window = timeline.bars[start_bar + intro_bars - 1]
            arr_end_bar = min(total_bars, end_bar + intro_bars)
            arr_start_beat = arr_start_window.start_beat + offset
            arr_end_beat = timeline.bars[arr_end_bar - 1].end_beat
        else:
            arr_start_beat = start_beat
            arr_end_beat = end_beat
        normalized.append(
            {
                "name": name[:40],
                "start_bar": start_bar,
                "end_bar": end_bar,
                "start_offset_beats": round(offset, 4),
                "transition_bars": transition,
                "start_beat": round(start_beat, 4),
                "end_beat": round(end_beat, 4),
                "play_from_beat": round(play_from, 4),
                "arrangement_start_beat": round(arr_start_beat, 4),
                "arrangement_end_beat": round(arr_end_beat, 4),
            }
        )
    return normalized


def _stored(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = ("name", "start_bar", "end_bar", "start_offset_beats", "transition_bars")
    return [{key: segment[key] for key in keys} for segment in segments]


def load_segments(
    store: Store, song_id: str
) -> tuple[dict[str, Any], SongScore, list[dict[str, Any]]]:
    if store.get_song(song_id) is None:
        raise SegmentError(f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise SegmentError("song has no confirmed score revision")
    revision, score = current
    raw = store.get_segments(song_id)
    if raw is None:
        legacy = score.metadata.get("segments") or []
        raw = legacy if isinstance(legacy, list) else []
    return revision, score, normalize_segments(score, raw)


def replace_segments(
    store: Store,
    song_id: str,
    segments: list[dict[str, Any]],
    *,
    message: str = "",
) -> tuple[dict[str, Any], SongScore, list[dict[str, Any]]]:
    del message  # kept for API compatibility; segments no longer create revisions
    revision, score, _existing = load_segments(store, song_id)
    normalized = normalize_segments(score, segments)
    store.save_segments(song_id, _stored(normalized))
    return revision, score, normalized
