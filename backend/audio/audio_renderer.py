"""FluidSynth CLI bridge: MIDI -> WAV plus numeric audio validation.

``pyfluidsynth`` is installed but its native library is not on the loader path
(``ImportError: Couldn't find the FluidSynth library``), so the renderer drives
the ``fluidsynth`` executable directly. Every render is verified by opening the
resulting WAV with :mod:`wave` and measuring it with NumPy; a zero-byte or silent
file is treated as a failure instead of a success.

Environment overrides:
    FLUIDSYNTH_PATH   path to fluidsynth.exe
    SOUNDFONT_PATH    path to a .sf2 / .sf3 SoundFont
"""

from __future__ import annotations

import os
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from backend.models.song_score import EPS

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_SOUNDFONT_NAME = "FluidR3Mono_GM.sf3"
DEFAULT_SAMPLE_RATE = 44100
DEFAULT_GAIN = 0.6
DEFAULT_TARGET_PEAK = 0.89  # about -1 dBFS
RENDER_TIMEOUT_SECONDS = 240

_WINDOWS_FALLBACKS = (
    Path(r"C:\Program Files\FluidSynth\bin\fluidsynth.exe"),
    Path(r"C:\Program Files (x86)\FluidSynth\bin\fluidsynth.exe"),
)

# Homebrew on Apple Silicon and Intel; `shutil.which` covers an activated PATH,
# these keep direct executions working when PATH is minimal.
_MACOS_FALLBACKS = (
    Path("/opt/homebrew/bin/fluidsynth"),
    Path("/usr/local/bin/fluidsynth"),
)


class AudioRenderError(RuntimeError):
    """Raised when FluidSynth is missing or the rendered audio is unusable."""


@dataclass(frozen=True)
class WavInfo:
    path: Path
    channels: int
    sample_rate: int
    sample_width: int
    frames: int
    duration_seconds: float
    peak: float
    rms: float
    clipping_ratio: float
    size_bytes: int


@dataclass(frozen=True)
class RenderResult:
    midi_path: Path
    wav_path: Path
    soundfont_path: Path
    fluidsynth_path: Path
    info: WavInfo
    command: tuple[str, ...]


def _unique(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in paths:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def find_fluidsynth() -> Path:
    """Locate ``fluidsynth.exe`` and raise a helpful error when it is absent."""
    candidates: list[Path] = []

    for variable in ("FLUIDSYNTH_PATH", "FLUIDSYNTH"):
        value = os.environ.get(variable)
        if value:
            candidate = Path(value)
            if candidate.is_dir():
                candidate = candidate / ("fluidsynth.exe" if os.name == "nt" else "fluidsynth")
            candidates.append(candidate)

    bundled = PROJECT_ROOT / "tools" / "fluidsynth"
    if bundled.is_dir():
        candidates.extend(sorted(bundled.glob("**/bin/fluidsynth.exe")))
        candidates.extend(sorted(bundled.glob("**/bin/fluidsynth")))

    on_path = shutil.which("fluidsynth")
    if on_path:
        candidates.append(Path(on_path))
    candidates.extend(_WINDOWS_FALLBACKS)
    candidates.extend(_MACOS_FALLBACKS)

    for candidate in _unique(candidates):
        if candidate.is_file():
            return candidate

    searched = "\n  ".join(str(path) for path in _unique(candidates)) or "  (no candidates)"
    raise AudioRenderError(
        "FluidSynth executable not found. Install it and/or set FLUIDSYNTH_PATH.\n"
        "macOS: brew install fluid-synth.\n"
        "Windows: winget install FluidSynth.FluidSynth, or unzip the official "
        "release under tools/fluidsynth/.\n"
        f"Searched:\n  {searched}"
    )


def find_soundfont(explicit: str | Path | None = None) -> Path:
    """Locate a piano SoundFont (.sf2 preferred, then .sf3)."""
    candidates: list[Path] = []

    if explicit:
        candidates.append(Path(explicit))
    env_value = os.environ.get("SOUNDFONT_PATH")
    if env_value:
        candidates.append(Path(env_value))

    assets = PROJECT_ROOT / "assets" / "soundfonts"
    if assets.is_dir():
        for pattern in ("*.sf2", "*.sf3"):
            candidates.extend(sorted(assets.glob(pattern)))

    for candidate in _unique(candidates):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate

    searched = "\n  ".join(str(path) for path in _unique(candidates)) or "  (no candidates)"
    raise AudioRenderError(
        "SoundFont not found. Put a licensed piano .sf2/.sf3 under "
        "assets/soundfonts/ or set SOUNDFONT_PATH.\n"
        f"Searched:\n  {searched}"
    )


def _friendly_soundfont_name(filename: str) -> str:
    lower = filename.lower()
    if "salamander" in lower:
        return "Salamander C5 三角钢琴 (开源高品质)"
    if "ydp" in lower:
        return "YDP Yamaha 三角钢琴 (开源立体声)"
    if "upright" in lower:
        return "Upright KW 立式钢琴 (开源立体声)"
    if "fluidr3mono" in lower:
        return "FluidR3 Mono 标准音色 (轻量)"
    return filename


def list_soundfonts() -> list[dict[str, object]]:
    """Return available SoundFont files under assets/soundfonts (and SOUNDFONT_PATH)."""
    assets = PROJECT_ROOT / "assets" / "soundfonts"
    files: list[Path] = []
    if assets.is_dir():
        for pattern in ("*.sf2", "*.sf3"):
            files.extend(sorted(assets.glob(pattern)))
    env_value = os.environ.get("SOUNDFONT_PATH")
    if env_value:
        env_path = Path(env_value)
        if env_path.is_file() and env_path.stat().st_size > 0:
            files.append(env_path)
    unique_files = [p for p in _unique(files) if p.is_file() and p.stat().st_size > 0]
    default_path: Path | None = None
    try:
        default_path = find_soundfont()
    except AudioRenderError:
        default_path = None
    return [
        {
            "id": path.name,
            "name": _friendly_soundfont_name(path.name),
            "format": path.suffix.lstrip(".").lower(),
            "size_mb": round(path.stat().st_size / (1024 * 1024), 1),
            "is_default": default_path is not None and path.resolve() == default_path.resolve(),
        }
        for path in unique_files
    ]


def resolve_soundfont(soundfont_id: str | None) -> Path | None:
    """Safely resolve a SoundFont filename from assets/soundfonts or SOUNDFONT_PATH."""
    if not soundfont_id:
        return None
    name = Path(soundfont_id).name
    if name != soundfont_id or name in ("", ".", ".."):
        raise AudioRenderError(f"invalid soundfont identifier: {soundfont_id!r}")
    candidate = PROJECT_ROOT / "assets" / "soundfonts" / name
    if candidate.is_file() and candidate.stat().st_size > 0:
        return candidate
    env_value = os.environ.get("SOUNDFONT_PATH")
    if env_value:
        env_path = Path(env_value)
        if env_path.name == name and env_path.is_file():
            return env_path
    raise AudioRenderError(f"soundfont not found: {soundfont_id}")


def inspect_wav(path: str | Path) -> WavInfo:
    """Measure a WAV file and reject files that cannot be played."""
    wav_path = Path(path)
    if not wav_path.is_file():
        raise AudioRenderError(f"WAV file was not created: {wav_path}")
    size = wav_path.stat().st_size
    if size <= 44:
        raise AudioRenderError(f"WAV file is empty or truncated ({size} bytes): {wav_path}")

    with wave.open(str(wav_path), "rb") as handle:
        channels = handle.getnchannels()
        sample_rate = handle.getframerate()
        sample_width = handle.getsampwidth()
        frames = handle.getnframes()
        raw = handle.readframes(frames)

    if sample_width != 2:
        raise AudioRenderError(
            f"expected 16-bit PCM audio, got sample width {sample_width} bytes: {wav_path}"
        )
    if frames <= 0 or not raw:
        raise AudioRenderError(f"WAV file contains no audio frames: {wav_path}")

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    clipping = float(np.mean(np.abs(samples) >= 0.999))

    if peak <= 0.001:
        raise AudioRenderError(f"WAV file is silent (peak {peak:.4f}): {wav_path}")

    return WavInfo(
        path=wav_path,
        channels=channels,
        sample_rate=sample_rate,
        sample_width=sample_width,
        frames=frames,
        duration_seconds=frames / sample_rate,
        peak=peak,
        rms=rms,
        clipping_ratio=clipping,
        size_bytes=size,
    )


def _normalize_wav(wav_path: Path, target_peak: float = DEFAULT_TARGET_PEAK) -> None:
    """Scale 16-bit PCM so the loudest sample sits near ``target_peak``.

    FluidSynth's raw output for a mono SoundFont at velocity 80 peaks around
    -20 dBFS, which is valid but unnecessarily quiet. Normalizing keeps the
    rendered file audible without changing its timing or timbre.
    """
    if not 0.0 < target_peak <= 1.0:
        raise AudioRenderError(f"target_peak must be in (0, 1], got {target_peak}")

    with wave.open(str(wav_path), "rb") as handle:
        channels = handle.getnchannels()
        sample_width = handle.getsampwidth()
        sample_rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())

    if sample_width != 2 or not raw:
        raise AudioRenderError(f"cannot normalize non 16-bit/empty WAV: {wav_path}")

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
    peak = float(np.max(np.abs(samples))) / 32768.0
    if peak <= 1e-6:
        raise AudioRenderError(f"cannot normalize silent WAV: {wav_path}")
    gain = target_peak / peak
    if 0.99 <= gain <= 1.01:
        return

    scaled = np.clip(samples * gain, -32768.0, 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(sample_width)
        handle.setframerate(sample_rate)
        handle.writeframes(scaled.tobytes())


def trim_wav_tail(
    wav_path: str | Path,
    duration_seconds: float,
    *,
    fade_seconds: float = 0.08,
) -> WavInfo:
    """Trim a rendered WAV to ``duration_seconds`` with a short fade-out.

    FluidSynth keeps the SoundFont release/reverb tail after the last note.  A
    trimmed export keeps the musical duration and removes that tail.  The file
    is rewritten in place; callers should only use a dedicated output path.
    """
    path = Path(wav_path)
    if duration_seconds <= 0:
        raise AudioRenderError(f"duration_seconds must be > 0, got {duration_seconds}")
    if fade_seconds < 0:
        raise AudioRenderError(f"fade_seconds must be >= 0, got {fade_seconds}")
    if not path.is_file():
        raise AudioRenderError(f"WAV file does not exist: {path}")

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        sample_width = handle.getsampwidth()
        sample_rate = handle.getframerate()
        frames = handle.getnframes()
        raw = handle.readframes(frames)

    if sample_width != 2 or not raw:
        raise AudioRenderError(f"cannot trim non 16-bit/empty WAV: {path}")
    target = min(frames, max(1, round(duration_seconds * sample_rate)))
    if target >= frames:
        return inspect_wav(path)

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
    samples = samples[: target * channels].copy()
    fade_frames = min(target, round(fade_seconds * sample_rate))
    if fade_frames > 1:
        fade = np.linspace(1.0, 0.0, fade_frames, dtype=np.float64)
        if channels > 1:
            fade = np.repeat(fade, channels)
        samples[-fade_frames * channels :] *= fade
    trimmed = np.clip(samples, -32768.0, 32767.0).astype(np.int16)

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(sample_width)
        handle.setframerate(sample_rate)
        handle.writeframes(trimmed.tobytes())
    return inspect_wav(path)


def render_midi_to_wav(
    midi_path: str | Path,
    wav_path: str | Path,
    *,
    soundfont: str | Path | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    gain: float = DEFAULT_GAIN,
    normalize: bool = True,
    trim_to_seconds: float | None = None,
    timeout: int = RENDER_TIMEOUT_SECONDS,
) -> RenderResult:
    """Render ``midi_path`` to ``wav_path`` with FluidSynth and validate the result."""
    midi = Path(midi_path).resolve()
    if not midi.is_file():
        raise AudioRenderError(f"MIDI file does not exist: {midi}")

    fluidsynth = find_fluidsynth()
    sf_path = Path(find_soundfont(soundfont)).resolve()
    wav = Path(wav_path).resolve()
    wav.parent.mkdir(parents=True, exist_ok=True)
    if wav.exists():
        wav.unlink()

    command = [
        str(fluidsynth),
        "-ni",
        "-g", str(gain),
        "-r", str(int(sample_rate)),
        "-F", str(wav),
        str(sf_path),
        str(midi),
    ]
    if not 0.0 < gain <= 2.0:
        raise AudioRenderError(f"gain must be in (0, 2], got {gain}")

    try:
        completed = subprocess.run(
            command,
            cwd=str(fluidsynth.parent),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioRenderError(
            f"FluidSynth timed out after {timeout}s while rendering {midi.name}"
        ) from exc
    except OSError as exc:
        raise AudioRenderError(f"could not start FluidSynth ({fluidsynth}): {exc}") from exc

    if completed.returncode != 0:
        raise AudioRenderError(
            "FluidSynth exited with code "
            f"{completed.returncode}\ncommand: {' '.join(command)}\n"
            f"stderr:\n{completed.stderr.strip()}"
        )
    if not wav.is_file():
        raise AudioRenderError(
            "FluidSynth reported success but no WAV file was written.\n"
            f"stderr:\n{completed.stderr.strip()}"
        )

    if normalize:
        _normalize_wav(wav)

    if trim_to_seconds is not None:
        trim_wav_tail(wav, trim_to_seconds)

    info = inspect_wav(wav)
    return RenderResult(
        midi_path=midi,
        wav_path=wav,
        soundfont_path=sf_path,
        fluidsynth_path=fluidsynth,
        info=info,
        command=tuple(command),
    )


def verify_expected_duration(info: WavInfo, expected_seconds: float, tolerance: float = 0.5) -> None:
    """Fail when the rendered audio is shorter than the score it came from."""
    if info.duration_seconds + tolerance < expected_seconds:
        raise AudioRenderError(
            f"rendered WAV is {info.duration_seconds:.2f}s but the score needs "
            f"{expected_seconds:.2f}s (+/- {tolerance}s)"
        )
    if abs(info.duration_seconds - expected_seconds) <= EPS:
        return
