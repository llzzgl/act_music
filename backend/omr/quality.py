"""Reference-vs-recognised comparison for score-image recognition."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.models.song_score import SongScore
from backend.music.musicxml_parser import parse_musicxml
from backend.music.theory import parse_key_name

# Audiveris often quantises to thirds of a beat; one third is still a match.
ONSET_TOLERANCE = 0.35
DURATION_TOLERANCE = 0.35


@dataclass(frozen=True)
class NoteDiff:
    pitch: int
    start_beat: float
    duration: float

    def as_dict(self) -> dict[str, object]:
        return {
            "pitch": self.pitch,
            "start_beat": round(self.start_beat, 4),
            "duration": round(self.duration, 4),
        }


@dataclass(frozen=True)
class RecognitionQuality:
    reference_notes: int
    recognized_notes: int
    matched: int
    missing: tuple[NoteDiff, ...] = ()
    extra: tuple[NoteDiff, ...] = ()
    onset_matches: int = 0
    duration_matches: int = 0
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
    def onset_accuracy(self) -> float:
        return self.onset_matches / self.reference_notes if self.reference_notes else 0.0

    @property
    def duration_accuracy(self) -> float:
        return self.duration_matches / self.reference_notes if self.reference_notes else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "reference_notes": self.reference_notes,
            "recognized_notes": self.recognized_notes,
            "matched": self.matched,
            "missing": [note.as_dict() for note in self.missing],
            "extra": [note.as_dict() for note in self.extra],
            "note_recall": round(self.note_recall, 4),
            "onset_accuracy": round(self.onset_accuracy, 4),
            "duration_accuracy": round(self.duration_accuracy, 4),
            "key_reference": self.key_reference,
            "key_recognized": self.key_recognized,
            "key_match": self.key_match,
            "time_signature_reference": self.time_signature_reference,
            "time_signature_recognized": self.time_signature_recognized,
            "time_signature_match": self.time_signature_match,
            "warnings": list(self.warnings),
        }


def compare_scores(reference: SongScore, recognized: SongScore) -> RecognitionQuality:
    """Compare two scores note by note without assuming identical engines."""
    reference_notes = sorted(reference.performance_notes(), key=lambda note: (note.start_beat, note.pitch))
    recognized_notes = sorted(recognized.performance_notes(), key=lambda note: (note.start_beat, note.pitch))

    used: set[int] = set()
    matched: list[tuple[object, object]] = []
    missing: list[NoteDiff] = []
    for expected in reference_notes:
        best_index = -1
        best_distance = ONSET_TOLERANCE
        for index, actual in enumerate(recognized_notes):
            if index in used or actual.pitch != expected.pitch:
                continue
            distance = abs(actual.start_beat - expected.start_beat)
            if distance <= best_distance:
                best_distance = distance
                best_index = index
        if best_index < 0:
            missing.append(NoteDiff(expected.pitch, expected.start_beat, expected.duration))
        else:
            used.add(best_index)
            matched.append((expected, recognized_notes[best_index]))

    extra = [
        NoteDiff(note.pitch, note.start_beat, note.duration)
        for index, note in enumerate(recognized_notes)
        if index not in used
    ]
    onset_matches = sum(
        1 for expected, actual in matched if abs(actual.start_beat - expected.start_beat) <= ONSET_TOLERANCE
    )
    duration_matches = sum(
        1 for expected, actual in matched if abs(actual.duration - expected.duration) <= DURATION_TOLERANCE
    )
    warnings: list[str] = []
    if missing:
        warnings.append(f"{len(missing)} reference note(s) were not recognised")
    if extra:
        warnings.append(f"{len(extra)} extra note(s) appeared in the recognised score")

    return RecognitionQuality(
        reference_notes=len(reference_notes),
        recognized_notes=len(recognized_notes),
        matched=len(matched),
        missing=tuple(missing),
        extra=tuple(extra),
        onset_matches=onset_matches,
        duration_matches=duration_matches,
        key_reference=_key_label(reference),
        key_recognized=_key_label(recognized),
        time_signature_reference=str(reference.time_signature),
        time_signature_recognized=str(recognized.time_signature),
        warnings=tuple(warnings),
    )


def compare_with_reference(reference_musicxml: str, recognized: SongScore) -> RecognitionQuality:
    """Parse a hand-checked MusicXML reference and compare it with a result."""
    parsed = parse_musicxml(reference_musicxml)
    if parsed.song_score is None:
        details = "; ".join(parsed.errors) or "no score"
        raise ValueError(f"reference score could not be parsed: {details}")
    return compare_scores(parsed.song_score, recognized)


def _key_label(score: SongScore) -> str:
    try:
        tonic, mode = parse_key_name(score.key)
    except ValueError:
        return score.key
    return f"{tonic}:{mode}"
