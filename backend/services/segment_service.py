"""Playback segment annotations stored with the current score revision.

Segments are deliberately *not* :class:`SongScore.sections`: the score's sections
must stay contiguous and cover the whole song, while a playback segment is an
arbitrary user bookmark.  They live in ``metadata["segments"]`` so the score
codec and manual-revision path can persist them without changing the model.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from backend.models.song_score import SongScore
from backend.services.score_edit import ScoreEditError, apply_score_edit
from backend.storage.db import Store
from backend.storage.score_codec import score_to_dict

MAX_TRANSITION_BARS = 2


class SegmentError(ValueError):
    """Raised when a segment annotation is invalid."""


def _bar_beats(score: SongScore) -> float:
    return score.time_signature.bar_beats


def normalize_segments(
    score: SongScore,
    raw_segments: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Validate user segments and add computed playback positions."""
    bar_beats = _bar_beats(score)
    total_bars = len(score.measures)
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
        if offset < 0 or offset >= bar_beats - 1e-9:
            raise SegmentError(
                f"segment {index + 1}: start_offset_beats must be 0..{bar_beats:g}"
            )
        if transition < 0 or transition > MAX_TRANSITION_BARS:
            raise SegmentError(
                f"segment {index + 1}: transition_bars must be 0..{MAX_TRANSITION_BARS}"
            )
        start_beat = (start_bar - 1) * bar_beats + offset
        end_beat = end_bar * bar_beats
        if start_beat >= end_beat - 1e-9:
            raise SegmentError(f"segment {index + 1}: start must be before end")
        play_from = max(0.0, start_beat - transition * bar_beats)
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
            }
        )
    return normalized


def _stored(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = ("name", "start_bar", "end_bar", "start_offset_beats", "transition_bars")
    return [{key: segment[key] for key in keys} for segment in segments]


def load_segments(store: Store, song_id: str) -> tuple[dict[str, Any], SongScore, list[dict[str, Any]]]:
    if store.get_song(song_id) is None:
        raise SegmentError(f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise SegmentError("song has no confirmed score revision")
    revision, score = current
    raw = score.metadata.get("segments") or []
    if not isinstance(raw, list):
        raw = []
    return revision, score, normalize_segments(score, raw)


def replace_segments(
    store: Store,
    song_id: str,
    segments: list[dict[str, Any]],
    *,
    message: str = "",
) -> tuple[dict[str, Any], SongScore, list[dict[str, Any]]]:
    _revision, score, _existing = load_segments(store, song_id)
    normalized = normalize_segments(score, segments)
    metadata = dict(score.metadata)
    metadata["segments"] = _stored(normalized)
    updated = replace(score, metadata=metadata)
    try:
        new_revision, saved = apply_score_edit(
            store,
            song_id,
            score_to_dict(updated),
            message=message.strip() or "update playback segments",
        )
    except ScoreEditError as exc:
        raise SegmentError(str(exc)) from exc
    return new_revision, saved, normalized
