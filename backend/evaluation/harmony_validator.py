"""Harmony risk checks: do the accompaniment notes agree with the chord labels?

These are *risk hints*, not correctness verdicts.  A melody note outside the
current chord may be a passing tone, neighbour, suspension or a deliberate
colour tone; the report therefore keeps a match ratio and points at the bars
worth a human look instead of declaring the harmony wrong.
"""

from __future__ import annotations

from itertools import pairwise

from backend.evaluation.evaluation_report import CheckResult, CheckStatus
from backend.models.song_score import EPS, Chord, MusicNote, SongScore
from backend.music.theory import CHORD_INTERVALS, chord_symbol


def _chord_pcs(chord: Chord) -> frozenset[int]:
    return frozenset((chord.root_pc + interval) % 12 for interval in CHORD_INTERVALS[chord.quality])


def _onset_in(note: MusicNote, start: float, end: float) -> bool:
    return start - EPS <= note.start_beat < end - EPS


def _sounding_at(notes: list[MusicNote], beat: float) -> list[MusicNote]:
    return [note for note in notes if note.start_beat <= beat + EPS < note.end_beat - EPS]


def _ratio(matched: int, total: int) -> float:
    return 1.0 if total == 0 else matched / total


def validate_harmony(score: SongScore) -> list[CheckResult]:
    """Compare accompaniment notes and bass movement with the chord timeline."""
    if not score.chords:
        return [
            CheckResult(
                name="harmony",
                status=CheckStatus.SKIP,
                message="the score has no chord annotations to check",
            )
        ]

    chords = sorted(score.chords, key=lambda chord: chord.start_beat)
    notes = list(score.performance_notes())
    strong_total = 0
    strong_matched = 0
    weak_bars: list[str] = []
    bass_total = 0
    bass_matched = 0
    bass_issues: list[str] = []

    for chord in chords:
        pcs = _chord_pcs(chord)
        strong_window = max(0.5, min(1.0, chord.duration / 4.0))
        onsets = [note for note in notes if _onset_in(note, chord.start_beat, chord.end_beat)]
        strong = [
            note
            for note in onsets
            if note.start_beat < chord.start_beat + strong_window - EPS
        ]
        window = strong or onsets
        if window:
            matched = sum(1 for note in window if note.pitch % 12 in pcs)
            strong_total += len(window)
            strong_matched += matched
            if _ratio(matched, len(window)) < 0.6:
                weak_bars.append(
                    f"{chord.symbol} at beat {chord.start_beat:g} "
                    f"({matched}/{len(window)} chord tones)"
                )

        sounding = _sounding_at(notes, chord.start_beat)
        if sounding:
            bass = min(sounding, key=lambda note: note.pitch)
            bass_total += 1
            if bass.pitch % 12 in pcs:
                bass_matched += 1
            elif len(bass_issues) < 5:
                bass_issues.append(
                    f"{chord.symbol} at beat {chord.start_beat:g}: bass pitch class "
                    f"{bass.pitch % 12} is outside the chord"
                )

    checks: list[CheckResult] = []
    ratio = _ratio(strong_matched, strong_total)
    if weak_bars:
        checks.append(
            CheckResult(
                name="chord_tone_match",
                status=CheckStatus.WARN,
                message=(
                    f"{len(weak_bars)} chord window(s) below 60% strong-beat chord tones: "
                    + "; ".join(weak_bars[:5])
                ),
                metrics={
                    "strong_beat_match": round(ratio, 4),
                    "weak_windows": len(weak_bars),
                },
            )
        )
    else:
        checks.append(
            CheckResult(
                name="chord_tone_match",
                status=CheckStatus.PASS,
                message=(
                    f"{strong_matched}/{strong_total} strong-beat notes are chord tones "
                    f"({ratio:.0%})"
                ),
                metrics={"strong_beat_match": round(ratio, 4)},
            )
        )

    if bass_issues:
        checks.append(
            CheckResult(
                name="bass_alignment",
                status=CheckStatus.WARN,
                message="; ".join(bass_issues),
                metrics={"bass_match": round(_ratio(bass_matched, bass_total), 4)},
            )
        )
    else:
        checks.append(
            CheckResult(
                name="bass_alignment",
                status=CheckStatus.PASS,
                message=f"bass notes agree with the chord in {bass_total} window(s)",
                metrics={"bass_match": 1.0 if bass_total else None},
            )
        )

    coverage_issues: list[str] = []
    gaps = 0
    for previous, current in pairwise(chords):
        if current.start_beat - previous.end_beat > 0.01:
            gaps += 1
    for measure in score.measures:
        if not any(
            chord.start_beat - EPS <= measure.start_beat < chord.end_beat - EPS
            for chord in chords
        ):
            coverage_issues.append(f"measure {measure.measure_number}")
    if coverage_issues or gaps:
        message = []
        if coverage_issues:
            message.append(f"{len(coverage_issues)} measure(s) without a chord: "
                           + ", ".join(coverage_issues[:5]))
        if gaps:
            message.append(f"{gaps} gap(s) between chord windows")
        checks.append(
            CheckResult(
                name="chord_coverage",
                status=CheckStatus.WARN,
                message="; ".join(message),
                metrics={"uncovered_measures": len(coverage_issues), "gaps": gaps},
            )
        )
    else:
        checks.append(
            CheckResult(
                name="chord_coverage",
                status=CheckStatus.PASS,
                message=f"{len(chords)} chord windows cover every measure contiguously",
            )
        )

    symbol_issues = [
        f"{chord.symbol} != {chord_symbol(chord.root_pc, chord.quality)} at beat "
        f"{chord.start_beat:g}"
        for chord in chords
        if chord.symbol.split("/")[0] != chord_symbol(chord.root_pc, chord.quality)
    ]
    if symbol_issues:
        checks.append(
            CheckResult(
                name="chord_symbol",
                status=CheckStatus.WARN,
                message="; ".join(symbol_issues[:5]),
                metrics={"mismatched_symbols": len(symbol_issues)},
            )
        )
    else:
        checks.append(
            CheckResult(
                name="chord_symbol",
                status=CheckStatus.PASS,
                message="display symbols agree with root and quality",
            )
        )
    return checks
