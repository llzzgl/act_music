"""Build a lightweight multi-note Salamander Grand Piano sample pack for Tone.Sampler.

Renders 30 notes (every minor third from A0 to C8) via FluidSynth using the
configured SoundFont, normalizes levels, applies a smooth tail fade, and encodes
to compact AAC (.m4a) files under ``frontend/public/piano-samples/salamander/``.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import mido
import numpy as np

from backend.audio.audio_renderer import find_fluidsynth, find_soundfont

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = PROJECT_ROOT / "frontend" / "public" / "piano-samples" / "salamander"

# Every minor third from A0 (MIDI 21) to C8 (MIDI 108): 30 samples.
SAMPLE_NOTES: tuple[tuple[str, str, int], ...] = (
    ("A0", "A0", 21),
    ("C1", "C1", 24),
    ("D#1", "Ds1", 27),
    ("F#1", "Fs1", 30),
    ("A1", "A1", 33),
    ("C2", "C2", 36),
    ("D#2", "Ds2", 39),
    ("F#2", "Fs2", 42),
    ("A2", "A2", 45),
    ("C3", "C3", 48),
    ("D#3", "Ds3", 51),
    ("F#3", "Fs3", 54),
    ("A3", "A3", 57),
    ("C4", "C4", 60),
    ("D#4", "Ds4", 63),
    ("F#4", "Fs4", 66),
    ("A4", "A4", 69),
    ("C5", "C5", 72),
    ("D#5", "Ds5", 75),
    ("F#5", "Fs5", 78),
    ("A5", "A5", 81),
    ("C6", "C6", 84),
    ("D#6", "Ds6", 87),
    ("F#6", "Fs6", 90),
    ("A6", "A6", 93),
    ("C7", "C7", 96),
    ("D#7", "Ds7", 99),
    ("F#7", "Fs7", 102),
    ("A7", "A7", 105),
    ("C8", "C8", 108),
)


def _write_single_note_midi(path: Path, midi_pitch: int, *, velocity: int = 92, hold_sec: float = 3.0) -> None:
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=1_000_000, time=0))  # 60 BPM => 1 beat = 1 sec
    track.append(mido.Message("program_change", program=0, time=0))
    track.append(mido.Message("note_on", note=midi_pitch, velocity=velocity, time=0))
    track.append(mido.Message("note_off", note=midi_pitch, velocity=0, time=int(round(hold_sec * 480))))
    mid.save(path)


def _postprocess_wav(src_wav: Path, dst_wav: Path, *, max_sec: float = 3.8, target_peak: float = 0.78) -> None:
    with wave.open(str(src_wav), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got {sampwidth * 8}-bit")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels)

    max_frames = int(round(max_sec * framerate))
    if len(data) > max_frames:
        data = data[:max_frames]

    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak > 1e-4:
        data = data * (target_peak / peak)

    fade_frames = min(len(data), int(round(0.18 * framerate)))
    if fade_frames > 0:
        fade = np.linspace(1.0, 0.0, fade_frames, dtype=np.float32)
        if channels > 1:
            data[-fade_frames:] *= fade[:, None]
        else:
            data[-fade_frames:] *= fade

    pcm = np.clip(np.round(data * 32767.0), -32768, 32767).astype(np.int16)
    with wave.open(str(dst_wav), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(framerate)
        wf.writeframes(pcm.tobytes())


def build_samples(out_dir: Path = DEFAULT_OUT_DIR, *, soundfont: Path | None = None) -> list[Path]:
    fluidsynth = find_fluidsynth()
    sf2 = soundfont or find_soundfont()

    out_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="piano-samples-") as tmp_dir:
        tmp = Path(tmp_dir)
        for _note_name, file_stem, midi_pitch in SAMPLE_NOTES:
            mid_path = tmp / f"{file_stem}.mid"
            raw_wav = tmp / f"{file_stem}_raw.wav"
            out_wav = out_dir / f"{file_stem}.wav"

            _write_single_note_midi(mid_path, midi_pitch, hold_sec=2.6)
            subprocess.run(
                [
                    str(fluidsynth),
                    "-ni",
                    "-q",
                    "-F",
                    str(raw_wav),
                    "-r",
                    "32000",
                    "-g",
                    "0.9",
                    str(sf2),
                    str(mid_path),
                ],
                check=True,
            )
            _postprocess_wav(raw_wav, out_wav, max_sec=3.2)
            generated.append(out_wav)
    return generated


def main() -> None:
    parser = argparse.ArgumentParser(description="Build lightweight Salamander piano .m4a samples")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--soundfont", type=Path, default=None)
    args = parser.parse_args()
    files = build_samples(args.out_dir, soundfont=args.soundfont)
    total_kb = sum(p.stat().st_size for p in files) / 1024.0
    print(f"Generated {len(files)} samples in {args.out_dir} ({total_kb:.1f} KB total)")


if __name__ == "__main__":
    main()
