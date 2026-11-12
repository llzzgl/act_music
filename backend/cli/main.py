"""Single-command phase 1 PoC.

Examples::

    backend\\.venv\\Scripts\\python.exe -m backend.cli.main
    backend\\.venv\\Scripts\\python.exe -m backend.cli.main --pattern arpeggio --tempo 72
    backend\\.venv\\Scripts\\python.exe -m backend.cli.main --no-render --json

The default run generates and renders all three accompaniment patterns with the
C -> G -> Am -> F progression, 4-bar intro, 8-bar body and 4-bar outro.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from backend.audio.audio_renderer import AudioRenderError, WavInfo, inspect_wav
from backend.music.midi_generator import inspect_midi
from backend.music.piano_arranger import PATTERNS
from backend.music.pipeline import (
    DEFAULT_AUDIO_DIR,
    DEFAULT_MIDI_DIR,
    DEFAULT_PROGRESSION,
    PocConfig,
    generate,
    summarize,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.cli.main",
        description="Generate a rule-based piano accompaniment, MIDI and WAV.",
    )
    parser.add_argument(
        "--pattern",
        choices=("all", *PATTERNS),
        default="all",
        help="accompaniment pattern (default: all three)",
    )
    parser.add_argument("--tempo", type=float, default=80.0, help="BPM (default: 80)")
    parser.add_argument("--key", default="C", help="major key, e.g. C or G (default: C)")
    parser.add_argument(
        "--progression",
        default=",".join(DEFAULT_PROGRESSION),
        help="comma separated chord symbols for the body (default: C,G,Am,F)",
    )
    parser.add_argument("--intro-bars", type=int, default=4)
    parser.add_argument("--body-bars", type=int, default=8)
    parser.add_argument("--outro-bars", type=int, default=4)
    parser.add_argument("--velocity", type=int, default=80)
    parser.add_argument("--soundfont", default=None, help="explicit .sf2/.sf3 path")
    parser.add_argument("--midi-dir", default=str(DEFAULT_MIDI_DIR))
    parser.add_argument("--wav-dir", default=str(DEFAULT_AUDIO_DIR))
    parser.add_argument(
        "--no-render",
        action="store_true",
        help="only write MIDI, skip FluidSynth rendering",
    )
    parser.add_argument(
        "--no-normalize",
        action="store_true",
        help="keep FluidSynth's raw level instead of normalizing the WAV",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="print a JSON report")
    return parser


def _progression(value: str) -> tuple[str, ...]:
    chords = tuple(part.strip() for part in value.split(",") if part.strip())
    if not chords:
        raise ValueError(f"invalid progression {value!r}")
    return chords


def _wav_payload(info: WavInfo) -> dict[str, Any]:
    return {
        "path": str(info.path.resolve()),
        "size_bytes": info.size_bytes,
        "channels": info.channels,
        "sample_rate": info.sample_rate,
        "frames": info.frames,
        "duration_seconds": round(info.duration_seconds, 3),
        "peak": round(info.peak, 4),
        "rms": round(info.rms, 4),
        "clipping_ratio": round(info.clipping_ratio, 6),
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    patterns = PATTERNS if args.pattern == "all" else (args.pattern,)
    base = PocConfig(
        pattern=patterns[0],
        key=args.key,
        tempo=args.tempo,
        progression=_progression(args.progression),
        intro_bars=args.intro_bars,
        body_bars=args.body_bars,
        outro_bars=args.outro_bars,
        velocity=args.velocity,
        normalize=not args.no_normalize,
        soundfont=args.soundfont,
    )

    results: list[dict[str, Any]] = []
    try:
        for pattern in patterns:
            config = PocConfig(
                pattern=pattern,
                key=base.key,
                tempo=base.tempo,
                time_signature=base.time_signature,
                progression=base.progression,
                intro_bars=base.intro_bars,
                body_bars=base.body_bars,
                outro_bars=base.outro_bars,
                velocity=base.velocity,
                normalize=base.normalize,
                soundfont=base.soundfont,
            )
            build = generate(
                config,
                render=not args.no_render,
                midi_dir=args.midi_dir,
                wav_dir=args.wav_dir,
            )
            payload: dict[str, Any] = {
                "pattern": pattern,
                "score": summarize(build.score),
                "midi": inspect_midi(build.midi_path),
                "wav": None,
            }
            if build.wav_path:
                payload["wav"] = _wav_payload(inspect_wav(build.wav_path))
            results.append(payload)
    except (ValueError, AudioRenderError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    report: dict[str, Any] = {
        "generator": "phase1-poc",
        "key": base.key,
        "tempo": base.tempo,
        "progression": list(base.progression),
        "rendered": not args.no_render,
        "results": results,
    }

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    print(
        f"Phase 1 PoC - {len(results)} pattern(s), "
        f"{base.key} major, {base.tempo:g} BPM, {','.join(base.progression)}"
    )
    for item in results:
        score = item["score"]
        midi = item["midi"]
        print(
            f"\n[{item['pattern']}] {score['total_bars']} bars / "
            f"{score['total_beats']:g} beats / {score['duration_seconds']:.1f}s"
        )
        print("  sections: " + ", ".join(
            f"{s['name']} bars {s['start_bar']}-{s['end_bar']}" for s in score["sections"]
        ))
        print(f"  chords  : " + " ".join(score["chords"]))
        print(
            f"  notes   : " + ", ".join(
                f"{name}={count}" for name, count in score["notes_per_track"].items()
            )
        )
        print(
            f"  MIDI    : {midi['path']} "
            f"({midi['track_count']} tracks, {midi['note_count']} notes, "
            f"{midi['duration_seconds']:.2f}s)"
        )
        if item["wav"]:
            wav = item["wav"]
            print(
                f"  WAV     : {wav['path']} "
                f"({wav['duration_seconds']:.2f}s, {wav['sample_rate']} Hz, "
                f"peak {wav['peak']:.3f}, rms {wav['rms']:.4f})"
            )
        else:
            print("  WAV     : skipped (--no-render)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
