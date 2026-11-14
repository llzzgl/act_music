"""Arrangement risk checks: ranges, bass motion, density, overlaps, sections.

Everything here is a *risk hint*.  A bass leap of a tenth can be exactly right
for a chorus, and a dense bar can be intentional; the validator only reports
counts and locations so the operator can listen to the suspicious bars.
"""

from __future__ import annotations

from itertools import pairwise

from backend.evaluation.evaluation_report import CheckResult, CheckStatus
from backend.models.song_score import EPS, Chord, MusicNote, SongScore, measure_at_beat
from backend.music.theory import CHORD_INTERVALS

#: Soft musical bounds used for warnings (MIDI numbers, C4 = 60).
LEFT_HAND_MAX = 64
RIGHT_HAND_MIN = 48
RIGHT_HAND_MAX = 96
MAX_BASS_LEAP = 12
MAX_NOTES_PER_BEAT = 6.0

_SUPPORTED_PATTERNS = ("block", "arpeggio", "bass_chord")


def _expected_notes_for_bar(pattern: str, chord: Chord | None) -> int | None:
    """Notes a full bar should contain, given the chord's tone count.

    Seventh chords add one tone per right-hand statement, so the shape is
    derived from the chord instead of a fixed triad count.
    """
    tones = 3 if chord is None else len(CHORD_INTERVALS[chord.quality])
    if pattern == "block":
        return tones * 2 + 1
    if pattern == "bass_chord":
        return tones * 2 + 2
    if pattern == "arpeggio":
        return 8 + 1
    return None


def _notes_by_voice(score: SongScore) -> dict[int, list[MusicNote]]:
    groups = {0: [], 1: []}
    for note in score.all_notes:
        groups.setdefault(note.voice, []).append(note)
    return groups


def _lowest_at(notes: list[MusicNote], beat: float) -> MusicNote | None:
    sounding = [note for note in notes if note.start_beat <= beat + EPS < note.end_beat - EPS]
    return min(sounding, key=lambda note: note.pitch) if sounding else None


def _check_hand_ranges(score: SongScore) -> CheckResult:
    groups = _notes_by_voice(score)
    right = groups.get(0, [])
    left = groups.get(1, [])
    if not right and not left:
        return CheckResult("hand_ranges", CheckStatus.SKIP, "the score has no sounding notes")
    problems: list[str] = []
    metrics: dict[str, object] = {}
    if left:
        low, high = min(note.pitch for note in left), max(note.pitch for note in left)
        metrics["left"] = [low, high]
        if high > LEFT_HAND_MAX:
            problems.append(f"left hand reaches pitch {high} (above {LEFT_HAND_MAX}); "
                            "check for an over-high bass line")
        if low < 21:
            problems.append(f"left hand goes below the piano range at pitch {low}")
    if right:
        low, high = min(note.pitch for note in right), max(note.pitch for note in right)
        metrics["right"] = [low, high]
        if low < RIGHT_HAND_MIN:
            problems.append(f"right hand drops to pitch {low} (below {RIGHT_HAND_MIN})")
        if high > RIGHT_HAND_MAX:
            problems.append(f"right hand reaches pitch {high} (above {RIGHT_HAND_MAX})")
    if problems:
        return CheckResult(
            "hand_ranges", CheckStatus.WARN, "; ".join(problems), metrics=metrics
        )
    return CheckResult(
        "hand_ranges",
        CheckStatus.PASS,
        f"left {metrics.get('left')} / right {metrics.get('right')} inside the soft bounds",
        metrics=metrics,
    )


def _check_bass_leaps(score: SongScore) -> CheckResult:
    if not score.chords:
        return CheckResult("bass_leaps", CheckStatus.SKIP, "no chord timeline to follow")
    left = _notes_by_voice(score).get(1, [])
    if not left:
        return CheckResult("bass_leaps", CheckStatus.SKIP, "the score has no left-hand notes")
    basses: list[tuple[float, int]] = []
    for chord in sorted(score.chords, key=lambda item: item.start_beat):
        note = _lowest_at(left, chord.start_beat)
        if note is not None:
            basses.append((chord.start_beat, note.pitch))
    leaps: list[str] = []
    for (beat, pitch), (_, next_pitch) in pairwise(basses):
        distance = abs(next_pitch - pitch)
        if distance > MAX_BASS_LEAP:
            measure = measure_at_beat(score.measures, beat)
            bar = measure.measure_number if measure else "?"
            leads = "up" if next_pitch > pitch else "down"
            leaps.append(f"bar {bar}: {leads} {distance} semitones ({pitch}->{next_pitch})")
    if leaps:
        return CheckResult(
            "bass_leaps",
            CheckStatus.WARN,
            f"{len(leaps)} bass leap(s) larger than {MAX_BASS_LEAP} semitones: "
            + "; ".join(leaps[:5]),
            metrics={"leaps": len(leaps)},
        )
    return CheckResult(
        "bass_leaps",
        CheckStatus.PASS,
        f"{len(basses)} bass moves stay within {MAX_BASS_LEAP} semitones",
        metrics={"bass_moves": len(basses)},
    )


def _check_density(score: SongScore) -> CheckResult:
    if not score.measures:
        return CheckResult("note_density", CheckStatus.SKIP, "the score has no measures")
    counts: list[tuple[int, int, float]] = []
    for measure in score.measures:
        inside = [
            note
            for note in score.all_notes
            if measure.start_beat - EPS <= note.start_beat < measure.end_beat - EPS
        ]
        density = len(inside) / measure.duration if measure.duration > 0 else 0.0
        counts.append((measure.measure_number, len(inside), density))
    busiest = max(counts, key=lambda item: item[2])
    empties = [bar for bar, count, _ in counts if count == 0]
    if busiest[2] > MAX_NOTES_PER_BEAT or empties:
        message = []
        if busiest[2] > MAX_NOTES_PER_BEAT:
            message.append(
                f"bar {busiest[0]} has {busiest[2]:.1f} notes/beat "
                f"(soft limit {MAX_NOTES_PER_BEAT:g})"
            )
        if empties:
            message.append(f"{len(empties)} empty bar(s): {empties[:5]}")
        return CheckResult(
            "note_density",
            CheckStatus.WARN,
            "; ".join(message),
            metrics={"max_notes_per_beat": round(busiest[2], 3), "empty_bars": len(empties)},
        )
    return CheckResult(
        "note_density",
        CheckStatus.PASS,
        f"densest bar is {busiest[2]:.1f} notes/beat",
        metrics={"max_notes_per_beat": round(busiest[2], 3)},
    )


def _check_cross_hand_overlap(score: SongScore) -> CheckResult:
    groups = _notes_by_voice(score)
    right = groups.get(0, [])
    left = groups.get(1, [])
    if not right or not left:
        return CheckResult("hand_overlap", CheckStatus.SKIP, "only one hand has notes")
    overlaps: list[str] = []
    for left_note in left:
        for right_note in right:
            if left_note.pitch != right_note.pitch:
                continue
            if (
                right_note.start_beat < left_note.end_beat - EPS
                and left_note.start_beat < right_note.end_beat - EPS
            ):
                overlaps.append(
                    f"pitch {left_note.pitch} sounds in both hands at "
                    f"beat {max(left_note.start_beat, right_note.start_beat):g}"
                )
                break
    if overlaps:
        return CheckResult(
            "hand_overlap",
            CheckStatus.WARN,
            f"{len(overlaps)} pitch(es) overlap between hands: " + "; ".join(overlaps[:5]),
            metrics={"overlaps": len(overlaps)},
        )
    return CheckResult(
        "hand_overlap", CheckStatus.PASS, "the hands do not share a sounding pitch"
    )


def _check_sections(score: SongScore) -> CheckResult:
    if not score.sections:
        return CheckResult("section_structure", CheckStatus.SKIP, "the score has no sections")
    problems: list[str] = []
    cursor = 1
    for section in sorted(score.sections, key=lambda item: item.start_bar):
        if section.start_bar != cursor:
            problems.append(
                f"section {section.name!r} starts at bar {section.start_bar}, expected {cursor}"
            )
        cursor = section.end_bar + 1
    if cursor - 1 != score.total_bars:
        problems.append(f"sections cover {cursor - 1} of {score.total_bars} bars")
    if problems:
        return CheckResult(
            "section_structure", CheckStatus.FAIL, "; ".join(problems),
            metrics={"sections": len(score.sections)},
        )
    return CheckResult(
        "section_structure",
        CheckStatus.PASS,
        f"{len(score.sections)} sections cover bars 1..{score.total_bars}",
    )


def _check_pattern_shape(score: SongScore) -> CheckResult:
    pattern = score.arrangement.pattern
    if pattern not in _SUPPORTED_PATTERNS:
        return CheckResult(
            "pattern_shape",
            CheckStatus.SKIP,
            f"pattern {pattern!r} has no fixed bar shape",
        )
    if len(score.measures) <= 1:
        return CheckResult("pattern_shape", CheckStatus.SKIP, "not enough bars to compare")

    chords = score.chords
    chord_index = 0
    deviations: list[str] = []
    expected_counts: set[int] = set()
    for measure in score.measures[:-1]:
        while (
            chord_index + 1 < len(chords)
            and chords[chord_index].end_beat <= measure.start_beat + EPS
        ):
            chord_index += 1
        chord = None
        if chord_index < len(chords):
            candidate = chords[chord_index]
            if candidate.start_beat <= measure.start_beat + EPS:
                chord = candidate
        expected = _expected_notes_for_bar(pattern, chord)
        if expected is None:  # pragma: no cover - guarded above
            continue
        expected_counts.add(expected)
        count = sum(
            1
            for note in score.all_notes
            if measure.start_beat - EPS <= note.start_beat < measure.end_beat - EPS
        )
        if count != expected:
            deviations.append(f"bar {measure.measure_number}: {count} notes (expected {expected})")
    expected_label = (
        str(next(iter(expected_counts)))
        if len(expected_counts) == 1
        else "varies by chord"
    )
    if deviations:
        return CheckResult(
            "pattern_shape",
            CheckStatus.WARN,
            f"{len(deviations)} bar(s) deviate from the {pattern} shape: "
            + "; ".join(deviations[:5]),
            metrics={"pattern": pattern, "expected": expected_label},
        )
    return CheckResult(
        "pattern_shape",
        CheckStatus.PASS,
        f"every full bar follows the {pattern} shape ({expected_label} notes)",
        metrics={"pattern": pattern, "expected": expected_label},
    )


def validate_arrangement(score: SongScore) -> list[CheckResult]:
    """All arrangement-level risk checks."""
    return [
        _check_hand_ranges(score),
        _check_bass_leaps(score),
        _check_density(score),
        _check_cross_hand_overlap(score),
        _check_sections(score),
        _check_pattern_shape(score),
    ]
