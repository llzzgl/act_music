"""End-to-end CLI test: one command builds MIDI for every pattern."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "backend.cli.main", *args],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
        check=False,
    )


def test_json_report_for_all_patterns(work_dir: Path) -> None:
    proc = run_cli(
        "--no-render",
        "--json",
        "--midi-dir",
        str(work_dir),
        "--wav-dir",
        str(work_dir),
    )
    assert proc.returncode == 0, proc.stderr

    report: dict[str, Any] = json.loads(proc.stdout)
    assert report["generator"] == "phase1-poc"
    assert report["key"] == "C"
    assert report["tempo"] == 80.0
    assert [item["pattern"] for item in report["results"]] == [
        "block",
        "arpeggio",
        "bass_chord",
    ]

    for item in report["results"]:
        assert item["score"]["total_bars"] == 16
        assert item["score"]["duration_seconds"] == 48.0
        assert item["midi"]["track_count"] == 2
        assert Path(item["midi"]["path"]).is_file()
        assert item["wav"] is None


def test_single_pattern_and_custom_tempo(work_dir: Path) -> None:
    proc = run_cli(
        "--pattern",
        "bass_chord",
        "--tempo",
        "96",
        "--no-render",
        "--json",
        "--midi-dir",
        str(work_dir),
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert len(report["results"]) == 1
    assert report["results"][0]["midi"]["duration_seconds"] == pytest.approx(40.0, abs=0.1)


def test_human_readable_output(work_dir: Path) -> None:
    proc = run_cli("--no-render", "--midi-dir", str(work_dir))
    assert proc.returncode == 0, proc.stderr
    assert "Phase 1 PoC" in proc.stdout
    assert "[block]" in proc.stdout
    assert "sections: intro bars 1-4" in proc.stdout


def test_invalid_chord_fails_with_a_clear_error(work_dir: Path) -> None:
    proc = run_cli(
        "--progression",
        "C,H",
        "--no-render",
        "--midi-dir",
        str(work_dir),
    )
    assert proc.returncode == 1
    assert "error:" in proc.stderr
    assert "H" in proc.stderr


def test_plan_report_for_musicxml() -> None:
    proc = run_cli(
        "--musicxml",
        str(PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"),
        "--plan",
        "--phrase-bars",
        "2",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr

    report = json.loads(proc.stdout)
    assert report["generator"] == "arrangement-plan"
    assert report["phrase_bars"] == 2
    plan = report["plan"]
    assert plan["total_bars"] == 2
    assert plan["phrases"][0]["cadence"] == "HC"
    assert [chord["roman"] for chord in plan["phrases"][0]["chords"]] == ["I", "V"]


def test_texture_pattern_for_musicxml(work_dir: Path) -> None:
    proc = run_cli(
        "--musicxml",
        str(PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"),
        "--pattern",
        "texture",
        "--no-render",
        "--no-evaluate",
        "--json",
        "--midi-dir",
        str(work_dir),
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert len(report["results"]) == 1
    item = report["results"][0]
    assert item["pattern"] == "texture"
    assert item["score"]["total_bars"] == 10
    assert item["midi"]["track_count"] == 2


def test_emotion_recommends_tempo_and_explicit_tempo_wins(work_dir: Path) -> None:
    base = [
        "--musicxml",
        str(PROJECT_ROOT / "backend" / "tests" / "fixtures" / "musicxml" / "c_major_basic.musicxml"),
        "--pattern",
        "texture",
        "--emotion",
        "reverent",
        "--no-render",
        "--no-evaluate",
        "--json",
        "--midi-dir",
        str(work_dir),
    ]
    proc = run_cli(*base)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["results"][0]["midi"]["duration_seconds"] == pytest.approx(40.0, abs=0.1)

    proc = run_cli(*base, "--tempo", "100")
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["results"][0]["midi"]["duration_seconds"] == pytest.approx(24.0, abs=0.1)
