"""Offline evaluation of inferred chords against hand-checked labels.

The dataset lives next to the fixtures as JSON so it can grow without touching
code.  Metrics are plain accuracies plus diagnostic confidence calibration
(mean confidence, Brier and ECE).  The underlying scores are heuristics and the
event confidence is a conservative margin mapping, not a posterior probability.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.models.chord_event import ChordAnalysis, ChordEvent
from backend.models.song_score import EPS


@dataclass(frozen=True)
class WindowLabel:
    """One hand-checked chord window from an annotation file."""

    start_beat: float
    duration: float
    root_pc: int
    quality: str
    bass_pc: int | None = None
    acceptable: tuple[tuple[int, str], ...] = ()

    def __post_init__(self) -> None:
        if (self.root_pc, self.quality) not in self.acceptable:
            object.__setattr__(
                self, "acceptable", ((self.root_pc, self.quality), *self.acceptable)
            )

    def accepts(self, root_pc: int, quality: str) -> bool:
        return (root_pc, quality) in self.acceptable


@dataclass(frozen=True)
class Annotation:
    name: str
    musicxml_path: Path
    key: str
    windows: tuple[WindowLabel, ...]


@dataclass(frozen=True)
class Evaluation:
    name: str
    windows: int
    top1_accuracy: float
    top3_recall: float
    root_accuracy: float
    quality_accuracy: float
    inversion_accuracy: float
    mean_confidence: float
    brier: float
    ece: float
    misses: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "windows": self.windows,
            "top1_accuracy": self.top1_accuracy,
            "top3_recall": self.top3_recall,
            "root_accuracy": self.root_accuracy,
            "quality_accuracy": self.quality_accuracy,
            "inversion_accuracy": self.inversion_accuracy,
            "mean_confidence": self.mean_confidence,
            "brier": self.brier,
            "ece": self.ece,
            "misses": list(self.misses),
        }


def load_annotation(path: Path | str) -> Annotation:
    """Read one hand-annotated chord file (paths resolve next to the JSON)."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    windows = tuple(
        WindowLabel(
            start_beat=float(item["start_beat"]),
            duration=float(item["duration"]),
            root_pc=int(item["root_pc"]),
            quality=str(item["quality"]),
            bass_pc=int(item["bass_pc"]) if item.get("bass_pc") is not None else None,
            acceptable=tuple(
                (int(pair[0]), str(pair[1])) for pair in item.get("acceptable", ())
            ),
        )
        for item in data["windows"]
    )
    return Annotation(
        name=str(data["name"]),
        musicxml_path=(path.parent / data["musicxml"]).resolve(),
        key=str(data["key"]),
        windows=windows,
    )


def load_dataset(directory: Path | str) -> tuple[Annotation, ...]:
    """Load every annotation in a directory, sorted by name for stable output."""
    paths = sorted(Path(directory).glob("*.json"))
    if not paths:
        raise FileNotFoundError(f"no chord annotations found in {directory}")
    return tuple(load_annotation(path) for path in paths)


def _selected_bass(event: ChordEvent) -> int:
    return event.root_pc if event.bass_pc is None else event.bass_pc


def evaluate(analysis: ChordAnalysis, annotation: Annotation, *, top_k: int = 3) -> Evaluation:
    """Compare one analysis to its hand-checked windows."""
    events = analysis.events
    if len(events) != len(annotation.windows):
        raise ValueError(
            f"{annotation.name}: analysis produced {len(events)} chords "
            f"but {len(annotation.windows)} windows are labelled"
        )

    top1_hits = 0
    top3_hits = 0
    root_hits = 0
    quality_hits = 0
    inversion_hits = 0
    confidences: list[float] = []
    outcomes: list[float] = []
    misses: list[str] = []

    for index, (event, label) in enumerate(zip(events, annotation.windows, strict=True)):
        if abs(event.start_beat - label.start_beat) > EPS:
            raise ValueError(
                f"{annotation.name}: window {index + 1} starts at {event.start_beat:g}, "
                f"label expects {label.start_beat:g}"
            )
        correct = 1.0 if label.accepts(event.root_pc, event.quality) else 0.0
        if correct:
            top1_hits += 1
        if event.confidence is not None:
            confidences.append(float(event.confidence))
            outcomes.append(correct)
        if any(
            label.accepts(candidate.root_pc, candidate.quality)
            for candidate in event.candidates[:top_k]
        ):
            top3_hits += 1
        if event.root_pc == label.root_pc:
            root_hits += 1
        if event.quality == label.quality:
            quality_hits += 1
        if _selected_bass(event) == (label.root_pc if label.bass_pc is None else label.bass_pc):
            inversion_hits += 1
        if not label.accepts(event.root_pc, event.quality):
            misses.append(
                f"window {index + 1} @ beat {event.start_beat:g}: "
                f"expected {'/'.join(f'{root}:{quality}' for root, quality in label.acceptable)} "
                f"got {event.root_pc}:{event.quality}"
            )

    total = len(events)
    if confidences:
        mean_confidence = sum(confidences) / len(confidences)
        brier = sum(
            (confidence - outcome) ** 2
            for confidence, outcome in zip(confidences, outcomes, strict=True)
        ) / len(confidences)
        # Ten equal-width bins; the dataset is small, so this is diagnostic only.
        ece = 0.0
        for index in range(10):
            lower, upper = index / 10, (index + 1) / 10
            bucket = [
                (confidence, outcome)
                for confidence, outcome in zip(confidences, outcomes, strict=True)
                if lower <= confidence < upper or (index == 9 and confidence == 1.0)
            ]
            if bucket:
                bucket_confidence = sum(item[0] for item in bucket) / len(bucket)
                bucket_accuracy = sum(item[1] for item in bucket) / len(bucket)
                ece += (len(bucket) / len(confidences)) * abs(
                    bucket_confidence - bucket_accuracy
                )
    else:
        mean_confidence = 0.0
        brier = 0.0
        ece = 0.0
    return Evaluation(
        name=annotation.name,
        windows=total,
        top1_accuracy=top1_hits / total,
        top3_recall=top3_hits / total,
        root_accuracy=root_hits / total,
        quality_accuracy=quality_hits / total,
        inversion_accuracy=inversion_hits / total,
        mean_confidence=mean_confidence,
        brier=brier,
        ece=ece,
        misses=tuple(misses),
    )


def evaluate_annotation(path: Path | str, *, top_k: int = 3) -> Evaluation:
    """Parse the annotated MusicXML, infer chords and score the result."""
    from backend.music.chord_analysis import analyze_chords  # local: music21 is heavy
    from backend.music.musicxml_parser import parse_musicxml

    annotation = load_annotation(path)
    result = parse_musicxml(annotation.musicxml_path)
    if result.song_score is None:
        raise ValueError(f"{annotation.name}: parse failed: {'; '.join(result.errors)}")
    analysis = analyze_chords(result.song_score, top_k=top_k)
    return evaluate(analysis, annotation, top_k=top_k)


def evaluate_dataset(directory: Path | str, *, top_k: int = 3) -> tuple[Evaluation, ...]:
    return tuple(
        evaluate_annotation(annotation_path, top_k=top_k)
        for annotation_path in sorted(Path(directory).glob("*.json"))
    )


def format_evaluations(evaluations: tuple[Evaluation, ...]) -> str:
    """Human-readable table; used by tests, docs and future CLI reporting."""
    header = (
        f"{'dataset':<26} {'win':>3} {'top1':>6} {'top3':>6} {'root':>6} "
        f"{'qual':>6} {'inv':>6} {'conf':>6} {'brier':>6} {'ece':>6}"
    )
    lines = [header, "-" * len(header)]
    for evaluation in evaluations:
        lines.append(
            f"{evaluation.name:<26} {evaluation.windows:>3} "
            f"{evaluation.top1_accuracy:>6.2f} {evaluation.top3_recall:>6.2f} "
            f"{evaluation.root_accuracy:>6.2f} {evaluation.quality_accuracy:>6.2f} "
            f"{evaluation.inversion_accuracy:>6.2f} "
            f"{evaluation.mean_confidence:>6.2f} {evaluation.brier:>6.3f} "
            f"{evaluation.ece:>6.3f}"
        )
        for miss in evaluation.misses:
            lines.append(f"  miss: {miss}")
    return "\n".join(lines)
