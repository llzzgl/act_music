"""Structure checks for :class:`~backend.models.song_score.SongScore`.

These checks deliberately duplicate parts of ``SongScore.validate()``: the
report must be able to *describe* a broken score (e.g. one loaded from an older
file) instead of raising on construction, and every problem must appear as a
named check rather than one opaque exception.
"""

from __future__ import annotations

from collections import Counter
from itertools import pairwise

from backend.evaluation.evaluation_report import CheckResult, CheckStatus
from backend.models.song_score import EPS, MusicNote, SongScore

_OVERLAP_TOLERANCE = 0.05


def _note_key(note: MusicNote) -> tuple[object, ...]:
    return (
        note.voice,
        note.pitch,
        round(note.start_beat, 6),
        round(note.duration, 6),
        note.part_id,
        note.staff_id,
        note.voice_id,
        note.tie.value,
    )


def _result(name: str, problems: list[str], message: str, **metrics: object) -> CheckResult:
    if problems:
        preview = "; ".join(problems[:5])
        if len(problems) > 5:
            preview += f"; ... ({len(problems)} total)"
        return CheckResult(name=name, status=CheckStatus.FAIL, message=preview, metrics=metrics)
    return CheckResult(name=name, status=CheckStatus.PASS, message=message, metrics=metrics)


def _check_note_timing(score: SongScore) -> CheckResult:
    notes = score.all_notes
    total_beats = score.total_beats
    problems: list[str] = []
    for note in notes:
        if note.duration <= EPS:
            problems.append(f"pitch {note.pitch} at beat {note.start_beat:g} has duration {note.duration:g}")
        if note.start_beat < -EPS:
            problems.append(f"pitch {note.pitch} starts at negative beat {note.start_beat:g}")
        if total_beats and note.end_beat > total_beats + 0.01:
            problems.append(
                f"pitch {note.pitch} ends at {note.end_beat:g} beyond song end {total_beats:g}"
            )
    return _result(
        "note_timing",
        problems,
        f"{len(notes)} notes all have positive duration inside the timeline",
        note_count=len(notes),
        total_beats=round(total_beats, 6),
    )


def _check_measure_timeline(score: SongScore) -> CheckResult:
    problems: list[str] = []
    measures = score.measures
    if not measures:
        return CheckResult(
            "measure_timeline", CheckStatus.FAIL, "the score contains no measures"
        )
    if abs(measures[0].start_beat) > EPS:
        problems.append(f"first measure starts at beat {measures[0].start_beat:g}, expected 0")
    for previous, current in pairwise(measures):
        if abs(current.start_beat - previous.end_beat) > 0.01:
            problems.append(
                f"measure {previous.measure_number} ends at {previous.end_beat:g} but "
                f"measure {current.measure_number} starts at {current.start_beat:g}"
            )
        if current.duration <= EPS:
            problems.append(f"measure {current.measure_number} has duration {current.duration:g}")
    return _result(
        "measure_timeline",
        problems,
        f"{len(measures)} measures are contiguous from beat 0",
        bars=len(measures),
        total_beats=round(score.total_beats, 6),
    )


def _check_measure_note_binding(score: SongScore) -> CheckResult:
    problems: list[str] = []
    buckets: list[Counter[tuple[object, ...]]] = []
    for measure in score.measures:
        buckets.append(Counter(_note_key(note) for note in measure.notes))
        for note in measure.notes:
            if not (measure.start_beat - EPS <= note.start_beat < measure.end_beat + EPS):
                problems.append(
                    f"measure {measure.measure_number} lists pitch {note.pitch} "
                    f"starting at beat {note.start_beat:g} outside the bar"
                )
    expected = Counter(_note_key(note) for note in score.all_notes)
    actual: Counter[tuple[object, ...]] = Counter()
    for bucket in buckets:
        actual.update(bucket)
    missing = expected - actual
    extra = actual - expected
    if missing:
        problems.append(f"{sum(missing.values())} note(s) missing from their measure window")
    if extra:
        problems.append(f"{sum(extra.values())} note(s) duplicated in measure windows")
    return _result(
        "measure_note_binding",
        problems,
        f"all {len(score.all_notes)} notes are bound to exactly one measure window",
        notes=len(score.all_notes),
    )


def _check_sections(score: SongScore) -> CheckResult:
    if not score.sections:
        return CheckResult("section_coverage", CheckStatus.SKIP, "the score has no sections")
    problems: list[str] = []
    cursor = 1
    ordered = sorted(score.sections, key=lambda section: section.start_bar)
    for section in ordered:
        if section.start_bar != cursor:
            problems.append(
                f"section {section.name!r} starts at bar {section.start_bar}, expected {cursor}"
            )
        if section.end_bar < section.start_bar:
            problems.append(f"section {section.name!r} ends before it starts")
        cursor = section.end_bar + 1
    if cursor - 1 != score.total_bars:
        problems.append(
            f"sections cover {cursor - 1} bars but the score has {score.total_bars} measures"
        )
    return _result(
        "section_coverage",
        problems,
        f"{len(ordered)} sections cover bars 1..{score.total_bars}",
        sections=[section.name for section in ordered],
    )


def _check_chords(score: SongScore) -> CheckResult:
    if not score.chords:
        return CheckResult("chord_timeline", CheckStatus.SKIP, "the score has no chord annotations")
    problems: list[str] = []
    ordered = sorted(score.chords, key=lambda chord: chord.start_beat)
    for previous, current in pairwise(ordered):
        if current.start_beat < previous.end_beat - 0.01:
            problems.append(
                f"chord {current.symbol} at beat {current.start_beat:g} overlaps "
                f"{previous.symbol} ending at {previous.end_beat:g}"
            )
    for chord in ordered:
        if chord.end_beat > score.total_beats + 0.01:
            problems.append(
                f"chord {chord.symbol} ends at {chord.end_beat:g} beyond song end "
                f"{score.total_beats:g}"
            )
    for measure in score.measures:
        if not any(
            chord.start_beat - EPS <= measure.start_beat < chord.end_beat - EPS
            for chord in ordered
        ):
            problems.append(f"measure {measure.measure_number} has no chord annotation")
    return _result(
        "chord_timeline",
        problems,
        f"{len(ordered)} chords cover every measure without overlap",
        chords=[chord.symbol for chord in ordered],
    )


def _check_tempo_map(score: SongScore) -> CheckResult:
    problems: list[str] = []
    marks = score.tempo_map
    if not marks:
        return CheckResult("tempo_map", CheckStatus.FAIL, "tempo_map is empty")
    if abs(marks[0].beat) > EPS:
        problems.append(f"first tempo mark is at beat {marks[0].beat:g}, expected 0")
    if abs(marks[0].bpm - score.tempo) > EPS:
        problems.append(f"tempo is {score.tempo:g} but the first mark says {marks[0].bpm:g}")
    for previous, current in pairwise(marks):
        if current.beat <= previous.beat + EPS:
            problems.append(
                f"tempo marks are not strictly increasing ({previous.beat:g} -> {current.beat:g})"
            )
        if current.bpm <= 0:
            problems.append(f"tempo mark at beat {current.beat:g} has bpm {current.bpm:g}")
    return _result(
        "tempo_map",
        problems,
        f"{len(marks)} tempo mark(s) are strictly ordered",
        marks=[[round(mark.beat, 6), round(mark.bpm, 6)] for mark in marks],
    )


def _check_events(score: SongScore) -> CheckResult:
    events = [*score.key_signature_events, *score.time_signature_events]
    if not events:
        return CheckResult("score_events", CheckStatus.SKIP, "the score has no key/time events")
    problems: list[str] = []
    for label, group in (
        ("key", score.key_signature_events),
        ("time", score.time_signature_events),
    ):
        if group and abs(group[0].beat) > EPS:
            problems.append(f"first {label} event is at beat {group[0].beat:g}, expected 0")
        for previous, current in pairwise(group):
            if current.beat <= previous.beat + EPS:
                problems.append(f"{label} events are not strictly increasing")
        for event in group:
            if event.beat > score.total_beats + EPS:
                problems.append(f"{label} event at beat {event.beat:g} is outside the song")
    return _result(
        "score_events",
        problems,
        f"{len(score.key_signature_events)} key / {len(score.time_signature_events)} time events",
        key_signature=score.key_signature,
        tonal_center=score.tonal_center,
    )


def _check_tracks(score: SongScore) -> CheckResult:
    if not score.tracks:
        return CheckResult("track_consistency", CheckStatus.SKIP, "the score has no performance tracks")
    problems: list[str] = []
    track_notes = [note for track in score.tracks for note in track.notes]
    if Counter(_note_key(note) for note in track_notes) != Counter(
        _note_key(note) for note in score.all_notes
    ):
        problems.append("track notes do not match the global note list")
    for track in score.tracks:
        for note in track.notes:
            if note.voice != track.hand.voice:
                problems.append(
                    f"track {track.name!r} contains voice {note.voice} note pitch {note.pitch}"
                )
    overlaps = 0
    for track in score.tracks:
        by_pitch: dict[int, list[MusicNote]] = {}
        for note in sorted(track.notes, key=lambda item: (item.pitch, item.start_beat)):
            by_pitch.setdefault(note.pitch, []).append(note)
        for pitch, same_pitch in by_pitch.items():
            for first, second in pairwise(same_pitch):
                if second.start_beat < first.end_beat - _OVERLAP_TOLERANCE:
                    overlaps += 1
                    if overlaps <= 5:
                        problems.append(
                            f"track {track.name!r} retriggers pitch {pitch} at "
                            f"{second.start_beat:g} before {first.end_beat:g}"
                        )
    return _result(
        "track_consistency",
        problems,
        f"{len(score.tracks)} tracks match the global notes without pitch overlap",
        tracks=len(score.tracks),
        overlap_count=overlaps,
    )


def _check_rests(score: SongScore) -> CheckResult:
    if not score.rests:
        return CheckResult("rest_timing", CheckStatus.SKIP, "the score has no notated rests")
    problems: list[str] = []
    for rest in score.rests:
        if rest.duration <= EPS:
            problems.append(f"rest at beat {rest.start_beat:g} has duration {rest.duration:g}")
        if rest.end_beat > score.total_beats + 0.01:
            problems.append(f"rest at beat {rest.start_beat:g} ends outside the song")
    return _result(
        "rest_timing",
        problems,
        f"{len(score.rests)} rests lie inside the timeline",
        rests=len(score.rests),
    )


def validate_score(score: SongScore) -> list[CheckResult]:
    """Every structure check, in report order."""
    return [
        _check_note_timing(score),
        _check_measure_timeline(score),
        _check_measure_note_binding(score),
        _check_tracks(score),
        _check_sections(score),
        _check_chords(score),
        _check_tempo_map(score),
        _check_events(score),
        _check_rests(score),
    ]
