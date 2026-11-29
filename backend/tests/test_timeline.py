"""Timeline contract tests: bar windows, pickup bars, tempo and DTO."""

from __future__ import annotations

import json

import pytest

from backend.models.song_score import (
    ArrangementConfig,
    Measure,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
)


def _score(
    durations: list[float],
    *,
    time_signature: TimeSignature | None = None,
    tempo_map: tuple[TempoMark, ...] = (TempoMark(0.0, 120.0),),
    events: tuple[TimeSignatureEvent, ...] = (),
) -> SongScore:
    if time_signature is None:
        time_signature = TimeSignature(4, 4)
    measures: list[Measure] = []
    start = 0.0
    for index, duration in enumerate(durations):
        measures.append(Measure(index + 1, start, duration))
        start += duration
    return SongScore(
        song_id="timeline-test",
        title="Timeline",
        key="C major",
        tempo=tempo_map[0].bpm,
        time_signature=time_signature,
        tempo_map=tempo_map,
        measures=tuple(measures),
        sections=(Section("body", 1, len(measures)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(pattern="none", body_bars=len(measures)),
        time_signature_events=events,
    )


def test_equal_bars_and_barline_belongs_to_next_bar() -> None:
    timeline = _score([4.0, 4.0, 4.0]).timeline()

    assert [bar.start_beat for bar in timeline.bars] == [0.0, 4.0, 8.0]
    assert timeline.bar_to_beat(2) == 4.0
    assert timeline.bar_to_beat(2, 1.5) == 5.5
    assert timeline.beat_to_bar(6.0) == (2, 2.0)
    assert timeline.beat_to_bar(4.0) == (2, 0.0)
    assert timeline.beat_to_bar(12.0) == (3, 4.0)


def test_pickup_bar_is_short_and_starts_the_timeline() -> None:
    timeline = _score([1.0, 4.0, 4.0]).timeline()

    assert timeline.bars[0].is_pickup is True
    assert timeline.bars[1].is_pickup is False
    assert timeline.bar_to_beat(1) == 0.0
    assert timeline.bar_to_beat(2) == 1.0
    assert timeline.beat_to_bar(1.0) == (2, 0.0)
    assert timeline.beat_to_bar(0.5) == (1, 0.5)
    assert timeline.bar_to_beat(3) == 5.0


def test_time_signature_change_uses_measure_durations() -> None:
    timeline = _score(
        [4.0, 3.0, 3.0],
        events=(
            TimeSignatureEvent(0.0, TimeSignature(4, 4)),
            TimeSignatureEvent(4.0, TimeSignature(3, 4)),
        ),
    ).timeline()

    assert timeline.bar_to_beat(2) == 4.0
    assert timeline.bar_to_beat(3) == 7.0
    assert timeline.beat_to_bar(7.0) == (3, 0.0)
    assert timeline.bars[1].time_signature == TimeSignature(3, 4)
    assert timeline.bars[2].time_signature == TimeSignature(3, 4)


def test_multi_segment_tempo_map_round_trips() -> None:
    timeline = _score(
        [4.0, 4.0, 4.0],
        tempo_map=(TempoMark(0.0, 120.0), TempoMark(4.0, 60.0)),
    )

    assert timeline.beat_to_seconds(4.0) == pytest.approx(2.0)
    assert timeline.beat_to_seconds(8.0) == pytest.approx(6.0)
    assert timeline.beat_to_seconds(12.0) == pytest.approx(10.0)
    assert timeline.seconds_to_beat(2.0) == pytest.approx(4.0)
    assert timeline.seconds_to_beat(6.0) == pytest.approx(8.0)
    assert timeline.duration_seconds == pytest.approx(10.0)


def test_song_score_helpers_delegate_to_timeline() -> None:
    score = _score([4.0, 4.0])

    assert score.bar_to_beat(2, 2.0) == 6.0
    assert score.beat_to_bar(6.0) == (2, 2.0)
    assert score.seconds_to_beat(2.0) == pytest.approx(4.0)
    assert score.seconds_to_bar(2.0) == (2, 0.0)


def test_timeline_dto_is_json_ready_and_json_serialisable() -> None:
    payload = _score([1.0, 3.0]).timeline().as_dict()

    assert payload["bars"][0]["is_pickup"] is True
    assert payload["bars"][0]["time_signature"] == "4/4"
    assert payload["bars"][1]["start_beat"] == 1.0
    assert payload["tempo_map"] == [{"beat": 0.0, "bpm": 120.0}]
    assert payload["total_beats"] == 4.0
    json.dumps(payload)
