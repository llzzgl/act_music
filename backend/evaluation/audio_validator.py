"""Signal-level checks for a rendered WAV.

These checks can only prove that the file is a valid, non-silent, non-clipped
rendering of the intended duration.  They say nothing about whether the harmony
is pleasant -- see :mod:`backend.evaluation.harmony_validator` and the manual
listening checklist for that.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from backend.evaluation.evaluation_report import CheckResult, CheckStatus

_MIN_PEAK = 0.01
_MAX_CLIPPING = 0.001
_MAX_DC_OFFSET = 0.01
_SILENCE_RMS = 1e-4
_SILENT_WINDOW_SECONDS = 0.25
_EXPECTED_SAMPLE_RATE = 44100


def _fail(name: str, message: str, **metrics: object) -> CheckResult:
    return CheckResult(name=name, status=CheckStatus.FAIL, message=message, metrics=metrics)


def _pass(name: str, message: str, **metrics: object) -> CheckResult:
    return CheckResult(name=name, status=CheckStatus.PASS, message=message, metrics=metrics)


def validate_audio(
    path: str | Path | None,
    *,
    expected_seconds: float | None = None,
) -> list[CheckResult]:
    """Decode the WAV and report signal-quality risks."""
    if path is None:
        return [CheckResult("wav_file", CheckStatus.SKIP, "no WAV path was supplied")]
    wav_path = Path(path)
    if not wav_path.is_file():
        return [_fail("wav_file", f"WAV file does not exist: {wav_path}")]

    try:
        with wave.open(str(wav_path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frames = handle.getnframes()
            raw = handle.readframes(frames)
    except (wave.Error, OSError) as exc:
        return [_fail("wav_file", f"cannot decode {wav_path.name}: {exc}")]

    if frames <= 0 or not raw:
        return [_fail("wav_file", f"{wav_path.name} contains no audio frames")]
    if sample_width != 2:
        return [_fail("sample_format", f"expected 16-bit PCM, got {sample_width * 8}-bit")]

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    duration = frames / sample_rate
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    clipping = float(np.mean(np.abs(samples) >= 0.999))
    dc_offset = float(np.mean(samples))

    checks: list[CheckResult] = [
        _pass(
            "wav_file",
            f"{wav_path.name}: {duration:.3f}s, {sample_rate} Hz, {channels} channel(s)",
            duration_seconds=round(duration, 3),
            sample_rate=sample_rate,
            channels=channels,
        )
    ]

    if peak < _MIN_PEAK or rms < 1e-4:
        checks.append(
            _fail("signal_level", f"signal is too quiet (peak {peak:.4f}, rms {rms:.5f})",
                  peak=round(peak, 4), rms=round(rms, 5))
        )
    else:
        checks.append(
            _pass(
                "signal_level",
                f"peak {peak:.3f}, rms {rms:.4f}",
                peak=round(peak, 4),
                rms=round(rms, 4),
            )
        )

    if clipping > _MAX_CLIPPING:
        checks.append(
            _fail("clipping", f"{clipping:.3%} of samples are clipped")
        )
    elif clipping > 0:
        checks.append(
            CheckResult(
                "clipping",
                CheckStatus.WARN,
                f"{clipping:.4%} of samples touch full scale",
                metrics={"clipping_ratio": round(clipping, 6)},
            )
        )
    else:
        checks.append(_pass("clipping", "no clipped samples"))

    if abs(dc_offset) > _MAX_DC_OFFSET:
        checks.append(_fail("dc_offset", f"DC offset {dc_offset:+.4f} exceeds ±0.01"))
    else:
        checks.append(_pass("dc_offset", f"DC offset {dc_offset:+.5f}"))

    if sample_rate != _EXPECTED_SAMPLE_RATE:
        checks.append(
            CheckResult(
                "sample_rate",
                CheckStatus.WARN,
                f"sample rate {sample_rate} Hz differs from {_EXPECTED_SAMPLE_RATE} Hz",
            )
        )
    else:
        checks.append(_pass("sample_rate", f"{sample_rate} Hz"))

    if expected_seconds is not None:
        if duration < expected_seconds - 0.5:
            checks.append(
                _fail(
                    "audio_duration",
                    f"WAV lasts {duration:.2f}s but the score needs {expected_seconds:.2f}s",
                    expected_seconds=round(expected_seconds, 2),
                )
            )
        elif duration > expected_seconds + 15:
            checks.append(
                CheckResult(
                    "audio_duration",
                    CheckStatus.WARN,
                    f"WAV lasts {duration:.2f}s, more than 15s beyond the "
                    f"{expected_seconds:.2f}s score (unexpected tail)",
                )
            )
        else:
            checks.append(
                _pass(
                    "audio_duration",
                    f"{duration:.2f}s covers the {expected_seconds:.2f}s score "
                    f"(including reverb tail)",
                )
            )

    window = max(1, int(sample_rate * _SILENT_WINDOW_SECONDS))
    usable = samples[: len(samples) - len(samples) % window]
    if len(usable) >= window:
        windows = usable.reshape(-1, window)
        window_rms = np.sqrt(np.mean(np.square(windows), axis=1))
        silent_ratio = float(np.mean(window_rms < _SILENCE_RMS))
    else:
        silent_ratio = 0.0
    if silent_ratio > 0.9:
        checks.append(_fail("silence", f"{silent_ratio:.0%} of the file is silent"))
    elif silent_ratio > 0.5:
        checks.append(
            CheckResult(
                "silence",
                CheckStatus.WARN,
                f"{silent_ratio:.0%} of {_SILENT_WINDOW_SECONDS:g}s windows are near-silent",
                metrics={"silent_ratio": round(silent_ratio, 4)},
            )
        )
    else:
        checks.append(
            _pass("silence", f"{silent_ratio:.1%} of windows are near-silent")
        )

    loud = np.flatnonzero(np.abs(samples) > 1e-3)
    if loud.size:
        leading = float(loud[0] / sample_rate)
        trailing = float((len(samples) - 1 - loud[-1]) / sample_rate)
        # FluidSynth adds a reverb tail of roughly 2-3 seconds after the last
        # note, so a trailing "silence" of up to 4 s is expected for a normal
        # render. Only longer tails (or a delayed start) suggest a real defect.
        if leading > 2 or trailing > 4:
            checks.append(
                CheckResult(
                    "audio_edges",
                    CheckStatus.WARN,
                    f"leading silence {leading:.2f}s, trailing silence {trailing:.2f}s",
                )
            )
        else:
            checks.append(
                _pass(
                    "audio_edges",
                    f"starts after {leading:.3f}s, ends {trailing:.3f}s early "
                    "(within the expected reverb tail)",
                )
            )

    if len(samples) > 1:
        jumps = np.abs(np.diff(samples))
        max_jump = float(np.max(jumps))
        jump_count = int(np.count_nonzero(jumps > 0.8))
        if jump_count > 10:
            checks.append(
                CheckResult(
                    "signal_jumps",
                    CheckStatus.WARN,
                    f"{jump_count} sample jumps above 0.8 (max {max_jump:.3f}); "
                    "possible clicks",
                    metrics={"max_jump": round(max_jump, 4), "jump_count": jump_count},
                )
            )
        else:
            checks.append(
                _pass("signal_jumps", f"largest sample step {max_jump:.3f}")
            )

    return checks
