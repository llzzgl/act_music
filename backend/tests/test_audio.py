"""FluidSynth rendering and numeric WAV validation."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from backend.audio.audio_renderer import (
    AudioRenderError,
    find_fluidsynth,
    find_soundfont,
    inspect_wav,
    trim_wav_tail,
    verify_expected_duration,
)


def test_fluidsynth_binary_is_available() -> None:
    executable = find_fluidsynth()
    assert executable.is_file()
    # The CLI is ``fluidsynth.exe`` on Windows and ``fluidsynth`` elsewhere.
    assert executable.name.lower() in {"fluidsynth", "fluidsynth.exe"}


def test_soundfont_is_available() -> None:
    soundfont = find_soundfont()
    assert soundfont.is_file()
    assert soundfont.suffix.lower() in {".sf2", ".sf3"}
    assert soundfont.stat().st_size > 1_000_000


def test_rendered_wav_contains_valid_audio(rendered_arpeggio) -> None:
    result = rendered_arpeggio
    assert Path(result.wav_path).is_file()
    assert Path(result.midi_path).is_file()

    info = inspect_wav(result.wav_path)
    assert info.size_bytes > 1_000_000
    assert info.sample_rate == 44100
    assert info.channels in (1, 2)
    assert info.duration_seconds == pytest.approx(48.0, abs=3.0)
    assert 0.5 <= info.peak <= 1.0
    assert info.rms >= 0.03
    assert info.clipping_ratio < 0.001


def test_verify_expected_duration_guards_short_renders(rendered_arpeggio) -> None:
    info = inspect_wav(rendered_arpeggio.wav_path)
    verify_expected_duration(info, 48.0)
    with pytest.raises(AudioRenderError, match="score needs"):
        verify_expected_duration(info, 120.0)


def test_missing_wav_is_rejected(work_dir: Path) -> None:
    with pytest.raises(AudioRenderError, match="was not created"):
        inspect_wav(work_dir / "missing.wav")


def test_silent_wav_is_rejected(work_dir: Path) -> None:
    silent = work_dir / "silent.wav"
    with wave.open(str(silent), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(b"\x00\x00" * 44100)

    with pytest.raises(AudioRenderError, match="silent"):
        inspect_wav(silent)


def test_truncated_wav_is_rejected(work_dir: Path) -> None:
    broken = work_dir / "broken.wav"
    broken.write_bytes(b"RIFF")
    with pytest.raises(AudioRenderError):
        inspect_wav(broken)


def test_render_requires_an_existing_midi_file(work_dir: Path) -> None:
    from backend.audio.audio_renderer import render_midi_to_wav

    with pytest.raises(AudioRenderError, match="MIDI file does not exist"):
        render_midi_to_wav(work_dir / "none.mid", work_dir / "none.wav")


def test_normalization_produces_a_consistent_peak(work_dir: Path) -> None:
    source = work_dir / "quiet.wav"
    samples = (np.sin(np.linspace(0, 100, 4410)) * 3000).astype(np.int16)
    with wave.open(str(source), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(samples.tobytes())

    from backend.audio.audio_renderer import _normalize_wav

    _normalize_wav(source, target_peak=0.89)
    info = inspect_wav(source)
    assert info.peak == pytest.approx(0.89, abs=0.01)


def test_trim_wav_tail_keeps_duration_and_fades(work_dir: Path) -> None:
    source = work_dir / "tail.wav"
    samples = (np.sin(np.linspace(0, 100, 88200)) * 12000).astype(np.int16)
    with wave.open(str(source), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(samples.tobytes())

    info = trim_wav_tail(source, 1.0)
    assert info.duration_seconds == pytest.approx(1.0, abs=0.01)
    assert info.frames == 44100
    assert info.peak > 0.0
