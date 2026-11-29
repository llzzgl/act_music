"""The independent hard chord dataset: structure and baseline metrics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.music.chord_evaluation import evaluate_annotation, load_annotation
from backend.music.musicxml_parser import parse_musicxml

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chords"


def _annotations(split: str):
    return [load_annotation(path) for path in sorted((FIXTURES / "expected" / split).glob("*.json"))]


@pytest.mark.parametrize(("split", "expected"), [("dev", 20), ("heldout", 10)])
def test_split_sizes(split: str, expected: int) -> None:
    annotations = _annotations(split)
    assert len(annotations) == expected
    assert len({item.name for item in annotations}) == expected


def test_dataset_has_100_to_150_windows() -> None:
    windows = sum(len(item.windows) for split in ("dev", "heldout") for item in _annotations(split))
    assert 100 <= windows <= 150


@pytest.mark.parametrize("split", ["dev", "heldout"])
def test_every_phrase_parses_and_matches_window_count(split: str) -> None:
    for annotation in _annotations(split):
        parsed = parse_musicxml(annotation.musicxml_path)
        assert parsed.song_score is not None, (annotation.name, parsed.errors)
        assert len(parsed.song_score.measures) == len(annotation.windows), annotation.name


def test_modulation_phrase_declares_key_change() -> None:
    raw = json.loads((FIXTURES / "expected" / "heldout" / "held_modulation_D_to_A.json").read_text(encoding="utf-8"))
    assert raw["key_change_bar"] == 5
    assert raw["windows"][4]["acceptable"] == [[9, "maj"]]


@pytest.mark.parametrize(("split", "min_top1"), [("dev", 0.99), ("heldout", 0.99)])
def test_hidden_dataset_accuracy_floor(split: str, min_top1: float) -> None:
    """Keep the Viterbi path from regressing the hand-checked hard dataset."""
    evaluations = [
        evaluate_annotation(path)
        for path in sorted((FIXTURES / "expected" / split).glob("*.json"))
    ]
    windows = sum(item.windows for item in evaluations)
    top1 = sum(item.top1_accuracy * item.windows for item in evaluations) / windows
    top3 = sum(item.top3_recall * item.windows for item in evaluations) / windows
    assert top1 >= min_top1
    assert top3 >= 0.99
