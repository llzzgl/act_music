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
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from backend.audio.audio_renderer import AudioRenderError, WavInfo, inspect_wav
from backend.evaluation import evaluate_song
from backend.music.midi_generator import inspect_midi
from backend.music.piano_arranger import PATTERNS
from backend.music.pipeline import (
    DEFAULT_AUDIO_DIR,
    DEFAULT_MIDI_DIR,
    DEFAULT_PROGRESSION,
    PocConfig,
    generate,
    generate_from_image,
    generate_from_jianpu,
    generate_from_musicxml,
    plan_from_jianpu,
    plan_from_musicxml,
    summarize,
)
from backend.music.texture_arranger import TEXTURE_PATTERN

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPORT_DIR = PROJECT_ROOT / "storage" / "reports"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.cli.main",
        description="Generate a rule-based piano accompaniment, MIDI and WAV.",
    )
    parser.add_argument(
        "--pattern",
        choices=("all", *PATTERNS, TEXTURE_PATTERN),
        default="all",
        help="accompaniment pattern (default: all three; texture is opt-in)",
    )
    parser.add_argument(
        "--tempo",
        type=float,
        default=None,
        help="BPM; jianpu defaults to the value in the image (else 80)",
    )
    parser.add_argument(
        "--key",
        default=None,
        help="override the key, e.g. C or G (jianpu defaults to the image)",
    )
    parser.add_argument(
        "--musicxml",
        default=None,
        help="arrange a MusicXML file instead of the built-in progression",
    )
    parser.add_argument(
        "--image",
        default=None,
        help="recognise a score image (PNG/JPG/PDF) and arrange the result",
    )
    parser.add_argument(
        "--jianpu",
        default=None,
        help="recognise a printed jianpu (numbered notation) image and arrange it",
    )
    parser.add_argument(
        "--base-octave",
        type=int,
        default=3,
        help="octave of jianpu degree 1 without dots (default: 3, so 1=A3)",
    )
    parser.add_argument(
        "--plan",
        action="store_true",
        help="analyse only: print an arrangement plan (no MIDI/WAV)",
    )
    parser.add_argument(
        "--phrase-bars",
        type=int,
        default=4,
        help="phrase length in bars for --plan (default: 4)",
    )
    parser.add_argument(
        "--body-repeats",
        type=int,
        default=2,
        help="jianpu: how many times to repeat the body (default: 2)",
    )
    parser.add_argument(
        "--no-song-sections",
        action="store_true",
        help="jianpu: use generic intro/outro instead of the song's own bars",
    )
    parser.add_argument(
        "--no-expression",
        action="store_true",
        help="disable phrase dynamics, cadence fills and sustain pedal",
    )
    parser.add_argument(
        "--melody-mode",
        choices=("throughout", "guide"),
        default="throughout",
        help="texture: keep the melody throughout or use it as a guide",
    )
    parser.add_argument(
        "--emotion",
        choices=("neutral", "passionate", "solemn", "reverent", "joyful"),
        default="neutral",
        help="mood preset: recommended tempo and texture/expression bias",
    )
    parser.add_argument(
        "--reference",
        default=None,
        help="hand-checked MusicXML reference used to score image recognition",
    )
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
    parser.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR))
    parser.add_argument(
        "--no-evaluate",
        action="store_true",
        help="skip the automated music quality report",
    )
    parser.add_argument(
        "--interlude-bars",
        type=int,
        default=0,
        help="bars of instrumental interlude after the body (basic patterns only)",
    )
    parser.add_argument(
        "--global-density",
        action="store_true",
        help="basic patterns: thin low-density sections using the global plan",
    )
    parser.add_argument(
        "--motif-sections",
        action="store_true",
        help="texture: quote the opening and closing melody in intro/outro",
    )
    parser.add_argument(
        "--trim-tail",
        action="store_true",
        help="trim FluidSynth's release/reverb tail to the score duration",
    )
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


def _result_payload(
    pattern: str,
    score: Any,
    midi_path: str,
    wav_path: str | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "pattern": pattern,
        "score": summarize(score),
        "midi": inspect_midi(midi_path),
        "wav": None,
    }
    if wav_path:
        payload["wav"] = _wav_payload(inspect_wav(wav_path))
    return payload


def _attach_evaluation(
    payload: dict[str, Any],
    score: Any,
    midi_path: str,
    wav_path: str | None,
    report_dir: str | Path,
    *,
    recognition: Any | None = None,
) -> None:
    """Run the automated report and persist it next to the other artifacts."""
    report = evaluate_song(score, midi_path=midi_path, wav_path=wav_path, recognition=recognition)
    payload["evaluation"] = report.as_dict()
    payload["manual_review_required"] = report.manual_review_required
    if report.recognition_grade:
        payload["recognition_grade"] = report.recognition_grade
    destination = Path(report_dir) / f"{score.song_id}-evaluation.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report.as_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    payload["evaluation_path"] = str(destination.resolve())


def _musicxml_results(
    args: argparse.Namespace,
    patterns: Sequence[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for pattern in patterns:
        build = generate_from_musicxml(
            args.musicxml,
            pattern=pattern,
            intro_bars=args.intro_bars,
            outro_bars=args.outro_bars,
            render=not args.no_render,
            midi_dir=args.midi_dir,
            wav_dir=args.wav_dir,
            soundfont=args.soundfont,
            normalize=not args.no_normalize,
            trim_tail=args.trim_tail,
            expression=not args.no_expression,
            melody_mode=args.melody_mode,
            emotion=args.emotion,
            motif_sections=args.motif_sections,
            global_density=args.global_density,
            interlude_bars=args.interlude_bars,
            tempo=args.tempo,
        )
        payload = _result_payload(pattern, build.score, build.midi_path, build.wav_path)
        payload["source_warnings"] = list(build.score.metadata.get("source_warnings", []))
        if not args.no_evaluate:
            _attach_evaluation(
                payload, build.score, build.midi_path, build.wav_path, args.report_dir
            )
        results.append(payload)
    return results


def _image_results(
    args: argparse.Namespace,
    patterns: Sequence[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for pattern in patterns:
        build = generate_from_image(
            args.image,
            pattern=pattern,
            intro_bars=args.intro_bars,
            outro_bars=args.outro_bars,
            render=not args.no_render,
            midi_dir=args.midi_dir,
            wav_dir=args.wav_dir,
            soundfont=args.soundfont,
            normalize=not args.no_normalize,
            trim_tail=args.trim_tail,
            reference=args.reference,
            expression=not args.no_expression,
            melody_mode=args.melody_mode,
            emotion=args.emotion,
            motif_sections=args.motif_sections,
            global_density=args.global_density,
            interlude_bars=args.interlude_bars,
            tempo=args.tempo,
        )
        payload = _result_payload(pattern, build.score, build.midi_path, build.wav_path)
        payload["recognition"] = build.score.metadata.get("recognition")
        payload["recognition_quality"] = build.score.metadata.get("recognition_quality")
        payload["recognition_grade"] = build.score.metadata.get("recognition_grade")
        payload["recognition_checks"] = build.score.metadata.get("recognition_checks")
        payload["source_warnings"] = list(build.score.metadata.get("recognition_warnings", []))
        if not args.no_evaluate:
            _attach_evaluation(
                payload,
                build.score,
                build.midi_path,
                build.wav_path,
                args.report_dir,
                recognition=build.score.metadata.get("recognition_result"),
            )
        results.append(payload)
    return results


def _jianpu_results(
    args: argparse.Namespace,
    patterns: Sequence[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for pattern in patterns:
        build = generate_from_jianpu(
            args.jianpu,
            pattern=pattern,
            intro_bars=args.intro_bars,
            outro_bars=args.outro_bars,
            render=not args.no_render,
            midi_dir=args.midi_dir,
            wav_dir=args.wav_dir,
            soundfont=args.soundfont,
            normalize=not args.no_normalize,
            trim_tail=args.trim_tail,
            base_octave=args.base_octave,
            key=args.key,
            tempo=args.tempo,
            body_repeats=args.body_repeats,
            song_sections=not args.no_song_sections,
            expression=not args.no_expression,
            melody_mode=args.melody_mode,
            emotion=args.emotion,
            motif_sections=args.motif_sections,
            global_density=args.global_density,
            interlude_bars=args.interlude_bars,
        )
        payload = _result_payload(pattern, build.score, build.midi_path, build.wav_path)
        payload["recognition"] = build.score.metadata.get("recognition")
        payload["source_warnings"] = list(
            build.score.metadata.get("recognition_warnings", [])
        )
        if not args.no_evaluate:
            _attach_evaluation(
                payload,
                build.score,
                build.midi_path,
                build.wav_path,
                args.report_dir,
                recognition=build.score.metadata.get("recognition_result"),
            )
        results.append(payload)
    return results


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    patterns = PATTERNS if args.pattern == "all" else (args.pattern,)
    extra_lines: list[str] = []
    try:
        sources = [name for name in ("musicxml", "image", "jianpu") if getattr(args, name)]
        if len(sources) > 1:
            raise ValueError("use only one of --musicxml, --image or --jianpu")
        if args.plan:
            if args.musicxml:
                plan = plan_from_musicxml(
                    args.musicxml,
                    phrase_bars=args.phrase_bars,
                )
            elif args.jianpu:
                plan = plan_from_jianpu(
                    args.jianpu,
                    base_octave=args.base_octave,
                    key=args.key,
                    tempo=args.tempo,
                    phrase_bars=args.phrase_bars,
                )
            else:
                raise ValueError("--plan requires --jianpu or --musicxml")
            report = {
                "generator": "arrangement-plan",
                "phrase_bars": args.phrase_bars,
                "plan": plan.as_dict(),
            }
            if args.as_json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                mode = plan.mode.replace("natural_", "")
                mode_label = "" if mode in plan.key.lower() else f" {mode}"
                print(
                    f"Arrangement plan - {plan.title}\n"
                    f"  {plan.key}{mode_label}, {plan.time_signature}, "
                    f"{plan.tempo:g} BPM, {plan.total_bars} bars, "
                    f"{plan.phrase_bars}-bar phrases"
                )
                print("   #  bars    section  cadence   tension  hd/vd  texture")
                for phrase in plan.phrases:
                    print(
                        f"  {phrase.index:2d}  {phrase.start_bar:2d}-{phrase.end_bar:<3d} "
                        f"{phrase.section:<8.8s} {phrase.cadence:<9.9s} "
                        f"{phrase.tension:5.2f}    "
                        f"{phrase.suggested_hd:.1f}/{phrase.suggested_vd}  "
                        f"{phrase.suggested_texture}"
                    )
                for warning in plan.warnings:
                    print(f"  warning: {warning}")
            return 0
        if args.jianpu:
            results = _jianpu_results(args, patterns)
            header = f"Jianpu recognition - {Path(args.jianpu).name} - {len(results)} pattern(s)"
            recognition = results[0].get("recognition") if results else None
            if recognition:
                extra_lines.append(
                    f"  recognition: {recognition['status']} "
                    f"({recognition['engine']} {recognition['engine_version']})"
                )
                for warning in recognition.get("warnings", [])[:5]:
                    extra_lines.append(f"  recognition warning: {warning}")
            report: dict[str, Any] = {
                "generator": "jianpu-recognition",
                "source": str(Path(args.jianpu).resolve()),
                "recognition": recognition,
                "rendered": not args.no_render,
                "results": results,
            }
        elif args.image:
            results = _image_results(args, patterns)
            header = f"Image recognition - {Path(args.image).name} - {len(results)} pattern(s)"
            recognition = results[0].get("recognition") if results else None
            if recognition:
                extra_lines.append(
                    f"  recognition: {recognition['status']} "
                    f"({recognition['engine']} {recognition['engine_version']})"
                )
                extra_lines.append(f"  MusicXML  : {recognition.get('mxl_path')}")
                for warning in recognition.get("warnings", [])[:5]:
                    extra_lines.append(f"  recognition warning: {warning}")
            quality = results[0].get("recognition_quality") if results else None
            if quality:
                extra_lines.append(
                    "  quality   : "
                    f"recall {quality['note_recall']:.3f}, "
                    f"onset {quality['onset_accuracy']:.3f}, "
                    f"duration {quality['duration_accuracy']:.3f}, "
                    f"key {'match' if quality['key_match'] else 'mismatch'}"
                )
            grade = results[0].get("recognition_grade") if results else None
            if grade:
                manual = bool((recognition or {}).get("manual_review_required"))
                extra_lines.append(
                    f"  grade     : {grade} (manual review {'required' if manual else 'not required'})"
                )
            report: dict[str, Any] = {
                "generator": "image-recognition",
                "source": str(Path(args.image).resolve()),
                "recognition": recognition,
                "rendered": not args.no_render,
                "results": results,
            }
        elif args.musicxml:
            results = _musicxml_results(args, patterns)
            warnings = results[0].get("source_warnings", []) if results else []
            header = f"MusicXML integration - {Path(args.musicxml).name} - {len(results)} pattern(s)"
            if warnings:
                extra_lines.append(f"  parser warnings: {len(warnings)}")
            report: dict[str, Any] = {
                "generator": "musicxml-integration",
                "source": str(Path(args.musicxml).resolve()),
                "rendered": not args.no_render,
                "results": results,
            }
        else:
            base = PocConfig(
                pattern=patterns[0],
                key=args.key or "C",
                tempo=args.tempo or 80.0,
                progression=_progression(args.progression),
                intro_bars=args.intro_bars,
                body_bars=args.body_bars,
                outro_bars=args.outro_bars,
                velocity=args.velocity,
                normalize=not args.no_normalize,
                trim_tail=args.trim_tail,
                soundfont=args.soundfont,
            )
            results = []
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
                    trim_tail=base.trim_tail,
                    soundfont=base.soundfont,
                )
                build = generate(
                    config,
                    render=not args.no_render,
                    midi_dir=args.midi_dir,
                    wav_dir=args.wav_dir,
                )
                payload = _result_payload(pattern, build.score, build.midi_path, build.wav_path)
                if not args.no_evaluate:
                    _attach_evaluation(
                        payload, build.score, build.midi_path, build.wav_path, args.report_dir
                    )
                results.append(payload)
            header = (
                f"Phase 1 PoC - {len(results)} pattern(s), "
                f"{base.key} major, {base.tempo:g} BPM, {','.join(base.progression)}"
            )
            report = {
                "generator": "phase1-poc",
                "key": base.key,
                "tempo": base.tempo,
                "progression": list(base.progression),
                "rendered": not args.no_render,
                "results": results,
            }
    except (ValueError, AudioRenderError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    print(header)
    for line in extra_lines:
        print(line)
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
        print("  chords  : " + " ".join(score["chords"]))
        print(
            "  notes   : " + ", ".join(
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
        evaluation = item.get("evaluation")
        if evaluation:
            summary = evaluation["summary"]
            print(
                f"  eval    : {summary['fail']} failed, {summary['warn']} warning(s), "
                f"{summary['pass']} passed -> {item.get('evaluation_path')}"
            )
            for warning in evaluation["warnings"][:5]:
                print(f"      {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
