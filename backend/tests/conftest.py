"""Shared pytest fixtures for the music engine tests.

Pytest's own ``tmp_path`` is intentionally not used: on this Windows sandbox a
pytest-created base temp directory receives an owner-only ACL through
``chmod``, which later sandboxed processes cannot enumerate. Artifacts therefore
live under ``storage/test-artifacts`` with normal inherited permissions.
"""

from __future__ import annotations

import shutil
import uuid
from itertools import pairwise
from pathlib import Path

import pytest

from backend.models.song_score import MusicNote
from backend.music.pipeline import PocConfig, generate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_ROOT = PROJECT_ROOT / "storage" / "test-artifacts"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def artifact_root() -> Path:
    if ARTIFACT_ROOT.exists():
        shutil.rmtree(ARTIFACT_ROOT, ignore_errors=True)
    ARTIFACT_ROOT.mkdir(parents=True, exist_ok=True)
    return ARTIFACT_ROOT


@pytest.fixture
def work_dir(artifact_root: Path) -> Path:
    path = artifact_root / uuid.uuid4().hex[:10]
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture(scope="session")
def rendered_arpeggio(artifact_root: Path):
    """Render the default arpeggio once; WAV inspection tests reuse it."""
    output = artifact_root / "rendered-arpeggio"
    output.mkdir(parents=True, exist_ok=True)
    config = PocConfig(pattern="arpeggio")
    return generate(config, render=True, midi_dir=output, wav_dir=output)


def assert_no_overlap(notes: list[MusicNote]) -> None:
    """Assert that one hand never retriggers a pitch before it has ended."""
    by_pitch: dict[int, list[MusicNote]] = {}
    for note in sorted(notes, key=lambda n: (n.pitch, n.start_beat)):
        by_pitch.setdefault(note.pitch, []).append(note)
    for pitch, same_pitch in by_pitch.items():
        for first, second in pairwise(same_pitch):
            assert second.start_beat >= first.end_beat - 1e-9, (
                f"pitch {pitch} retriggered at {second.start_beat} "
                f"before {first.end_beat}"
            )
