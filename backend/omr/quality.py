"""Reference-vs-recognised comparison for score-image recognition."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.models.song_score import MusicNote, SongScore
from backend.music.musicxml_parser import parse_musicxml
from backend.music.theory import parse_key_name
from backend.omr.rhythm_repair import is_valid_note_duration

# Default tolerances (Audiveris often quantises to thirds of a beat)
ONSET_TOLERANCE = 0.35
DURATION_TOLERANCE = 0.35
MUSICAL_DURATION_TOLERANCE = 0.05

# Per-engine matching tolerances: (onset_match_tol, duration_match_tol)
ENGINE_TOLERANCES: dict[str, tuple[float, float]] = {
    "dolce_jianpu": (0.15, 0.15),
    "gemini_jianpu": (0.25, 0.25),
    "rule_based_jianpu": (0.25, 0.25),
    "audiveris": (0.35, 0.35),
}


def engine_tolerances(engine: str | None) -> tuple[float, float]:
    key = str(engine or "").strip().lower()
    return ENGINE_TOLERANCES.get(key, (ONSET_TOLERANCE, DURATION_TOLERANCE))


@dataclass(frozen=True)
class NoteDiff:
    pitch: int
    start_beat: float
    duration: float
    error_type: str = "unmatched"
    expected_pitch: int | None = None
    expected_duration: float | None = None

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "pitch": self.pitch,
            "start_beat": round(self.start_beat, 4),
            "duration": round(self.duration, 4),
            "error_type": self.error_type,
        }
        if self.expected_pitch is not None:
            out["expected_pitch"] = self.expected_pitch
        if self.expected_duration is not None:
            out["expected_duration"] = round(self.expected_duration, 4)
        return out


@dataclass(frozen=True)
class RecognitionQuality:
    reference_notes: int
    recognized_notes: int
    matched: int
    missing: tuple[NoteDiff, ...] = ()
    extra: tuple[NoteDiff, ...] = ()
    onset_matches: int = 0
    duration_matches: int = 0
    strict_duration_matches: int = 0
    pitch_matches: int = 0
    octave_matches: int = 0
    octave_errors: tuple[NoteDiff, ...] = ()
    semitone_errors: tuple[NoteDiff, ...] = ()
    duration_errors: tuple[NoteDiff, ...] = ()
    mean_onset_beat_error: float = 0.0
    bar_rhythm_integrity_rate: float = 1.0
    auto_fix_precision: float | None = None
    human_review_rate: float = 0.0
    engine: str = "unknown"
    onset_match_tolerance: float = ONSET_TOLERANCE
    duration_match_tolerance: float = DURATION_TOLERANCE
    key_reference: str = ""
    key_recognized: str = ""
    time_signature_reference: str = ""
    time_signature_recognized: str = ""
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def key_match(self) -> bool:
        return self.key_reference == self.key_recognized

    @property
    def time_signature_match(self) -> bool:
        return self.time_signature_reference == self.time_signature_recognized

    @property
    def note_recall(self) -> float:
        return self.matched / self.reference_notes if self.reference_notes else 0.0

    @property
    def pitch_accuracy(self) -> float:
        return self.pitch_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def octave_accuracy(self) -> float:
        return self.octave_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def onset_accuracy(self) -> float:
        return self.onset_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def duration_accuracy(self) -> float:
        return self.duration_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def strict_musical_duration_accuracy(self) -> float:
        return self.strict_duration_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def missing_note_rate(self) -> float:
        return len(self.missing) / self.reference_notes if self.reference_notes else 0.0

    @property
    def extra_note_rate(self) -> float:
        return len(self.extra) / self.recognized_notes if self.recognized_notes else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "engine": self.engine,
            "onset_match_tolerance": self.onset_match_tolerance,
            "duration_match_tolerance": self.duration_match_tolerance,
            "reference_notes": self.reference_notes,
            "recognized_notes": self.recognized_notes,
            "matched": self.matched,
            "missing": [note.as_dict() for note in self.missing],
            "extra": [note.as_dict() for note in self.extra],
            "note_recall": round(self.note_recall, 4),
            "pitch_accuracy": round(self.pitch_accuracy, 4),
            "octave_accuracy": round(self.octave_accuracy, 4),
            "onset_accuracy": round(self.onset_accuracy, 4),
            "duration_accuracy": round(self.duration_accuracy, 4),
            "strict_musical_duration_accuracy": round(self.strict_musical_duration_accuracy, 4),
            "mean_onset_beat_error": round(self.mean_onset_beat_error, 4),
            "missing_note_rate": round(self.missing_note_rate, 4),
            "extra_note_rate": round(self.extra_note_rate, 4),
            "bar_rhythm_integrity_rate": round(self.bar_rhythm_integrity_rate, 4),
            "auto_fix_precision": (
                round(self.auto_fix_precision, 4)
                if self.auto_fix_precision is not None
                else None
            ),
            "human_review_rate": round(self.human_review_rate, 4),
            "octave_errors": [e.as_dict() for e in self.octave_errors],
            "semitone_errors": [e.as_dict() for e in self.semitone_errors],
            "duration_errors": [e.as_dict() for e in self.duration_errors],
            "octave_error_count": len(self.octave_errors),
            "semitone_error_count": len(self.semitone_errors),
            "duration_error_count": len(self.duration_errors),
            "key_reference": self.key_reference,
            "key_recognized": self.key_recognized,
            "key_match": self.key_match,
            "time_signature_reference": self.time_signature_reference,
            "time_signature_recognized": self.time_signature_recognized,
            "time_signature_match": self.time_signature_match,
            "warnings": list(self.warnings),
        }


def _compute_bar_rhythm_integrity(score: SongScore) -> float:
    if not score.measures:
        return 1.0
    pickup_bars = {
        int(p.get("bar", -1))
        for p in score.metadata.get("pickup_bars", [])
        if isinstance(p, dict)
    }
    valid_bars = 0
    for measure in score.measures:
        if measure.measure_number in pickup_bars:
            valid_bars += 1
            continue
        ts = measure.time_signature or score.time_signature
        bar_rests = [
            r
            for r in score.rests
            if measure.start_beat - 1e-4 <= r.start_beat < measure.end_beat - 1e-4
        ]
        durs = [n.duration for n in measure.notes] + [r.duration for r in bar_rests]
        if durs and abs(sum(durs) - ts.bar_beats) <= 0.05 and all(
            is_valid_note_duration(d, allow_tuplet=True) for d in durs
        ):
            valid_bars += 1
    return valid_bars / len(score.measures)


def _compute_human_review_rate(score: SongScore) -> float:
    ver_rep = score.metadata.get("verification_report")
    if isinstance(ver_rep, dict):
        issues = ver_rep.get("issues") or []
        total_notes = max(1, len(score.notes))
        flagged = {
            (it.get("bar_number"), it.get("note_index"))
            for it in issues
            if isinstance(it, dict) and it.get("note_index") is not None
        }
        return min(1.0, len(flagged) / total_notes)
    oct_pending = sum(
        1 for r in score.metadata.get("octave_fixes", []) if isinstance(r, dict) and not r.get("applied")
    )
    return min(1.0, oct_pending / max(1, len(score.notes)))


def _compute_auto_fix_precision(
    recognized: SongScore,
    reference_notes: list[MusicNote],
    onset_tol: float,
) -> float | None:
    applied_fixes = [
        r
        for r in recognized.metadata.get("octave_fixes", [])
        if isinstance(r, dict) and r.get("applied")
    ]
    if not applied_fixes:
        return None
    correct = 0
    for fix in applied_fixes:
        sb = float(fix.get("start_beat", -1.0))
        after_p = int(fix.get("after_pitch", -1))
        matched_ref = next(
            (rn for rn in reference_notes if abs(rn.start_beat - sb) <= onset_tol),
            None,
        )
        if matched_ref is not None and matched_ref.pitch == after_p:
            correct += 1
    return correct / len(applied_fixes)


def compare_scores(
    reference: SongScore,
    recognized: SongScore,
    *,
    engine: str | None = None,
) -> RecognitionQuality:
    """Compare two scores note by note with repeated-note matching and error taxonomy."""
    resolved_engine = str(engine or recognized.metadata.get("engine") or "unknown")
    onset_tol, dur_match_tol = engine_tolerances(resolved_engine)

    reference_notes = sorted(
        reference.performance_notes(), key=lambda note: (note.start_beat, note.pitch)
    )
    recognized_notes = sorted(
        recognized.performance_notes(), key=lambda note: (note.start_beat, note.pitch)
    )

    used_rec: set[int] = set()
    used_ref: set[int] = set()
    matched_pairs: list[tuple[MusicNote, MusicNote]] = []

    # Pass 1: Optimal repeated-note aware matching for exact pitch
    # Score candidates by (onset_diff + 0.25 * duration_diff) so repeated identical pitches
    # align in chronological order rather than greedily stealing an adjacent beat.
    exact_candidates: list[tuple[float, int, int]] = []
    for r_idx, expected in enumerate(reference_notes):
        for a_idx, actual in enumerate(recognized_notes):
            if actual.pitch != expected.pitch:
                continue
            onset_d = abs(actual.start_beat - expected.start_beat)
            if onset_d <= onset_tol:
                dur_d = abs(actual.duration - expected.duration)
                exact_candidates.append((onset_d + 0.25 * dur_d, r_idx, a_idx))
    exact_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    for _cost, r_idx, a_idx in exact_candidates:
        if r_idx in used_ref or a_idx in used_rec:
            continue
        used_ref.add(r_idx)
        used_rec.add(a_idx)
        matched_pairs.append((reference_notes[r_idx], recognized_notes[a_idx]))

    # Pass 2: Classify remaining nearby notes into octave_errors vs semitone_errors
    octave_errors: list[NoteDiff] = []
    semitone_errors: list[NoteDiff] = []
    near_candidates: list[tuple[float, int, int]] = []
    for r_idx, expected in enumerate(reference_notes):
        if r_idx in used_ref:
            continue
        for a_idx, actual in enumerate(recognized_notes):
            if a_idx in used_rec:
                continue
            onset_d = abs(actual.start_beat - expected.start_beat)
            if onset_d <= onset_tol:
                is_oct = (actual.pitch % 12) == (expected.pitch % 12)
                is_semi = abs(actual.pitch - expected.pitch) <= 2
                if is_oct or is_semi:
                    near_candidates.append((onset_d, r_idx, a_idx))
    near_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    for _cost, r_idx, a_idx in near_candidates:
        if r_idx in used_ref or a_idx in used_rec:
            continue
        used_ref.add(r_idx)
        used_rec.add(a_idx)
        expected = reference_notes[r_idx]
        actual = recognized_notes[a_idx]
        if (actual.pitch % 12) == (expected.pitch % 12):
            octave_errors.append(
                NoteDiff(
                    pitch=actual.pitch,
                    start_beat=actual.start_beat,
                    duration=actual.duration,
                    error_type="octave_error",
                    expected_pitch=expected.pitch,
                    expected_duration=expected.duration,
                )
            )
        else:
            semitone_errors.append(
                NoteDiff(
                    pitch=actual.pitch,
                    start_beat=actual.start_beat,
                    duration=actual.duration,
                    error_type="semitone_error",
                    expected_pitch=expected.pitch,
                    expected_duration=expected.duration,
                )
            )

    missing = [
        NoteDiff(expected.pitch, expected.start_beat, expected.duration, error_type="missing")
        for r_idx, expected in enumerate(reference_notes)
        if r_idx not in used_ref
    ]
    extra = [
        NoteDiff(actual.pitch, actual.start_beat, actual.duration, error_type="extra")
        for a_idx, actual in enumerate(recognized_notes)
        if a_idx not in used_rec
    ]

    onset_matches = sum(
        1 for exp, act in matched_pairs if abs(act.start_beat - exp.start_beat) <= onset_tol
    )
    duration_matches = sum(
        1 for exp, act in matched_pairs if abs(act.duration - exp.duration) <= dur_match_tol
    )
    strict_duration_matches = sum(
        1
        for exp, act in matched_pairs
        if abs(act.duration - exp.duration) <= MUSICAL_DURATION_TOLERANCE
    )
    duration_errors = [
        NoteDiff(
            pitch=act.pitch,
            start_beat=act.start_beat,
            duration=act.duration,
            error_type="duration_error",
            expected_pitch=exp.pitch,
            expected_duration=exp.duration,
        )
        for exp, act in matched_pairs
        if abs(act.duration - exp.duration) > MUSICAL_DURATION_TOLERANCE
    ]

    onset_errors = [abs(act.start_beat - exp.start_beat) for exp, act in matched_pairs]
    mean_onset_err = (sum(onset_errors) / len(onset_errors)) if onset_errors else 0.0

    # Pitch accuracy = exact pitch matches; octave accuracy = exact pitch + semitone-errors in same octave
    pitch_matches = len(matched_pairs)
    octave_matches = len(matched_pairs) + sum(
        1
        for err in semitone_errors
        if err.expected_pitch is not None and (err.pitch // 12) == (err.expected_pitch // 12)
    )

    warnings: list[str] = []
    if missing:
        warnings.append(f"{len(missing)} reference note(s) were not recognised")
    if extra:
        warnings.append(f"{len(extra)} extra note(s) appeared in the recognised score")
    if octave_errors:
        warnings.append(f"{len(octave_errors)} octave error(s) detected")
    if semitone_errors:
        warnings.append(f"{len(semitone_errors)} semitone/chromatic error(s) detected")

    return RecognitionQuality(
        reference_notes=len(reference_notes),
        recognized_notes=len(recognized_notes),
        matched=len(matched_pairs),
        missing=tuple(missing),
        extra=tuple(extra),
        onset_matches=onset_matches,
        duration_matches=duration_matches,
        strict_duration_matches=strict_duration_matches,
        pitch_matches=pitch_matches,
        octave_matches=octave_matches,
        octave_errors=tuple(octave_errors),
        semitone_errors=tuple(semitone_errors),
        duration_errors=tuple(duration_errors),
        mean_onset_beat_error=mean_onset_err,
        bar_rhythm_integrity_rate=_compute_bar_rhythm_integrity(recognized),
        auto_fix_precision=_compute_auto_fix_precision(recognized, reference_notes, onset_tol),
        human_review_rate=_compute_human_review_rate(recognized),
        engine=resolved_engine,
        onset_match_tolerance=onset_tol,
        duration_match_tolerance=dur_match_tol,
        key_reference=_key_label(reference),
        key_recognized=_key_label(recognized),
        time_signature_reference=str(reference.time_signature),
        time_signature_recognized=str(recognized.time_signature),
        warnings=tuple(warnings),
    )


def compare_with_reference(
    reference_musicxml: str,
    recognized: SongScore,
    *,
    engine: str | None = None,
) -> RecognitionQuality:
    """Parse a hand-checked MusicXML reference and compare it with a result."""
    parsed = parse_musicxml(reference_musicxml)
    if parsed.song_score is None:
        details = "; ".join(parsed.errors) or "no score"
        raise ValueError(f"reference score could not be parsed: {details}")
    return compare_scores(parsed.song_score, recognized, engine=engine)


def _key_label(score: SongScore) -> str:
    try:
        tonic, mode = parse_key_name(score.key)
    except ValueError:
        return score.key
    return f"{tonic}:{mode}"
