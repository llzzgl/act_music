"""Manual note corrections on top of an OMR score revision (M5.3)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from backend.models.song_score import (
    Measure,
    SongScore,
    with_measure_notes,
)
from backend.storage.db import Store
from backend.storage.score_codec import score_from_dict


class ScoreEditError(ValueError):
    """Raised when an edited score payload cannot become a new revision."""


def _measures_unchanged(old: tuple[Measure, ...], new: tuple[Measure, ...]) -> bool:
    if len(old) != len(new):
        return False
    return all(
        a.measure_number == b.measure_number
        and abs(a.start_beat - b.start_beat) < 1e-6
        and abs(a.duration - b.duration) < 1e-6
        for a, b in zip(old, new, strict=True)
    )


def _signature_at(score: SongScore, beat: float):
    active = None
    for event in score.time_signature_events:
        if event.beat <= beat + 1e-6:
            active = event.time_signature
    return active


def _refresh_measure_signatures(score: SongScore) -> SongScore:
    if not score.time_signature_events:
        return score
    measures = tuple(
        replace(
            measure,
            time_signature=_signature_at(score, measure.start_beat) or measure.time_signature,
        )
        for measure in score.measures
    )
    return replace(score, measures=measures)


def apply_score_edit(
    store: Store,
    song_id: str,
    score_data: dict[str, Any],
    *,
    message: str = "",
) -> tuple[dict[str, Any], SongScore]:
    """Validate an edited score payload and store it as a new manual revision.

    The original OMR revision is never modified: every save appends a revision whose
    ``source`` is ``manual`` and whose parent is the current revision. Editing the
    measure grid (adding/removing bars or changing bar lengths) is not supported in
    M5.3; notes and key/time signatures are.
    """

    if store.get_song(song_id) is None:
        raise ScoreEditError(f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise ScoreEditError("song has no current score revision")
    revision, old_score = current

    try:
        score = score_from_dict(score_data)
    except Exception as exc:  # codec raises ValueError / TypeError / KeyError
        raise ScoreEditError(f"invalid score payload: {exc}") from exc

    if not _measures_unchanged(old_score.measures, score.measures):
        raise ScoreEditError(
            "the measure grid cannot be edited yet; only notes, parts and key/time "
            "signatures can change"
        )

    score = _refresh_measure_signatures(score)
    if score.time_signature_events:
        score = replace(score, time_signature=score.time_signature_events[0].time_signature)
    if "dolce_svg" in score.metadata:
        clean_meta = {k: v for k, v in score.metadata.items() if k != "dolce_svg"}
        score = replace(score, metadata=clean_meta)
    try:
        score = replace(score, measures=with_measure_notes(score.measures, score.notes))
        score.validate()
    except ValueError as exc:
        raise ScoreEditError(f"edited score is inconsistent: {exc}") from exc

    validation = {
        "message": message.strip(),
        "edited_from": revision["id"],
        "note_count_before": len(old_score.all_notes),
        "note_count_after": len(score.all_notes),
    }
    new_revision = store.add_revision(
        song_id,
        score,
        source="manual",
        recognition_run_id=revision.get("recognition_run_id"),
        parent_revision_id=revision["id"],
        validation=validation,
    )
    return new_revision, score
