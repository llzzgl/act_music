"""Chord analysis, correction and arrangement rendering for the M5.4 workbench.

The durable state is always a :class:`~backend.storage.db.Store`: an analysis row
points at one immutable ``SongScore`` revision, and every manual edit writes a new
analysis row (old arrangements are marked ``stale``).  Rendering builds a fresh
accompaniment from the current analysis and records the arrangement version plus
its MIDI/WAV assets.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from backend.audio.audio_renderer import (
    DEFAULT_GAIN,
    DEFAULT_SAMPLE_RATE,
    render_midi_to_wav,
    verify_expected_duration,
)
from backend.models.chord_event import (
    ChordAnalysis,
    ChordEvent,
    ChordSource,
    analysis_from_dict,
    analysis_to_dict,
)
from backend.models.song_score import QUALITY_SYMBOLS, SongScore
from backend.music.chord_analysis import analyze_chords
from backend.music.chord_editing import manual_edit, manual_symbol, restore_auto
from backend.music.emotion import get_emotion, tempo_source
from backend.music.midi_generator import write_midi
from backend.music.pipeline import build_score_from_analysis
from backend.music.theory import CHORD_INTERVALS
from backend.music.transpose import (
    resolve_transpose,
    transpose_chord_analysis,
    transpose_score,
)
from backend.services.segment_service import normalize_segments
from backend.storage.db import Store

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ASSET_ROOT = PROJECT_ROOT / "storage" / "app" / "assets"
ENGINE_VERSION = "mido-timeline-1"
MIN_SPLIT_BEATS = 0.25


class ChordEditError(ValueError):
    """Raised when a chord edit or arrangement request is invalid."""


def _current(store: Store, song_id: str) -> tuple[dict[str, Any], SongScore]:
    if store.get_song(song_id) is None:
        raise ChordEditError("song not found")
    current = store.current_score(song_id)
    if current is None:
        raise ChordEditError("song has no score revision")
    return current


def _row_analysis(row: dict[str, Any]) -> ChordAnalysis:
    return analysis_from_dict(json.loads(row["analysis_json"]))


def analysis_from_score(score: SongScore) -> ChordAnalysis | None:
    """Return the score's prefilled chord grid, if it carries one.

    Jianpu recognition stores a complete bar-aligned grid in metadata (printed
    symbols plus inferred fallbacks); MusicXML scores normally have none.  This
    keeps the first chord view faithful to the page while leaving the manual
    chord editor fully editable.
    """
    grid = score.metadata.get("chord_grid")
    if grid:
        events = tuple(
            ChordEvent(
                root_pc=int(item["root_pc"]),
                quality=str(item["quality"]),
                start_beat=float(item["start_beat"]),
                duration=float(item["duration"]),
                bass_pc=None if item.get("bass_pc") is None else int(item["bass_pc"]),
                inversion=int(item.get("inversion", 0)),
                symbol=str(item.get("symbol", "")),
                confidence=item.get("confidence"),
                source=ChordSource(str(item.get("source", "printed"))),
            )
            for item in grid
        )
        if events:
            return ChordAnalysis(
                key_signature=score.key,
                tonal_center=score.tonal_center or score.key,
                events=events,
                warnings=tuple(str(item) for item in score.metadata.get("chord_warnings", [])),
            )
    if score.chords:
        events = tuple(
            ChordEvent(
                root_pc=chord.root_pc,
                quality=chord.quality,
                start_beat=chord.start_beat,
                duration=chord.duration,
                bass_pc=chord.bass_pc,
                symbol=chord.symbol,
                source=ChordSource.PRINTED,
            )
            for chord in score.chords
        )
        return ChordAnalysis(
            key_signature=score.key,
            tonal_center=score.tonal_center or score.key,
            events=events,
        )
    return None


def load_analysis(
    store: Store,
    song_id: str,
    *,
    recompute: bool = False,
) -> tuple[dict[str, Any], ChordAnalysis]:
    """Return the newest analysis for the current revision, analysing if needed."""
    revision, score = _current(store, song_id)
    if not recompute:
        row = store.latest_chord_analysis(song_id, revision["id"])
        if row is not None:
            return row, _row_analysis(row)
        prefilled = analysis_from_score(score)
        if prefilled is not None:
            source = "printed" if any(
                event.source is ChordSource.PRINTED for event in prefilled.events
            ) else "score"
            row = store.add_chord_analysis(
                song_id,
                revision["id"],
                digest=prefilled.digest,
                analysis=analysis_to_dict(prefilled),
                source=source,
            )
            return row, prefilled
    analysis = analyze_chords(score, split_two_chord_bars=True)
    row = store.add_chord_analysis(
        song_id,
        revision["id"],
        digest=analysis.digest,
        analysis=analysis_to_dict(analysis),
        source="inferred",
    )
    return row, analysis


def _save(
    store: Store,
    song_id: str,
    revision_id: str,
    analysis: ChordAnalysis,
    *,
    previous: dict[str, Any] | None = None,
    source: str = "manual",
) -> tuple[dict[str, Any], ChordAnalysis]:
    row = store.add_chord_analysis(
        song_id,
        revision_id,
        digest=analysis.digest,
        analysis=analysis_to_dict(analysis),
        source=source,
    )
    if previous is not None:
        store.mark_arrangements_stale(previous["id"])
    return row, analysis


def get_analysis(store: Store, song_id: str) -> tuple[dict[str, Any], ChordAnalysis]:
    return load_analysis(store, song_id)


def recompute_analysis(store: Store, song_id: str) -> tuple[dict[str, Any], ChordAnalysis]:
    return load_analysis(store, song_id, recompute=True)


def edit_window(
    store: Store,
    song_id: str,
    index: int,
    *,
    root_pc: int | None = None,
    quality: str | None = None,
    inversion: int = 0,
    symbol: str | None = None,
) -> tuple[dict[str, Any], ChordAnalysis]:
    if quality is not None and quality not in QUALITY_SYMBOLS:
        raise ChordEditError(f"unsupported chord quality {quality!r}")
    row, analysis = load_analysis(store, song_id)
    if not 0 <= index < len(analysis.events):
        raise ChordEditError(f"chord index {index} is outside the current windows")
    event = analysis.events[index]
    if symbol is not None:
        try:
            edited = manual_symbol(analysis, index, symbol)
        except (IndexError, ValueError) as exc:
            raise ChordEditError(str(exc)) from exc
        revision, _ = _current(store, song_id)
        return _save(store, song_id, revision["id"], edited, previous=row)

    chosen_quality = event.quality if quality is None else quality
    if inversion >= len(CHORD_INTERVALS[chosen_quality]):
        raise ChordEditError(
            f"{chosen_quality} has {len(CHORD_INTERVALS[chosen_quality])} chord tones; "
            f"inversion {inversion} is not available"
        )
    try:
        edited = manual_edit(
            analysis,
            index,
            root_pc=root_pc,
            quality=quality,
            inversion=inversion,
            is_locked=True,
        )
    except (IndexError, ValueError) as exc:
        raise ChordEditError(str(exc)) from exc
    revision, _ = _current(store, song_id)
    return _save(store, song_id, revision["id"], edited, previous=row)


def split_window(
    store: Store,
    song_id: str,
    index: int,
    at_beat: float,
    *,
    min_beats: float = MIN_SPLIT_BEATS,
) -> tuple[dict[str, Any], ChordAnalysis]:
    row, analysis = load_analysis(store, song_id)
    if not 0 <= index < len(analysis.events):
        raise ChordEditError(f"chord index {index} is outside the current windows")
    event = analysis.events[index]
    if not (event.start_beat + min_beats <= at_beat <= event.end_beat - min_beats):
        raise ChordEditError(
            f"split point must leave at least {min_beats:g} beats on both sides "
            f"of window {index} ({event.start_beat:g}..{event.end_beat:g})"
        )
    first = replace(event, duration=at_beat - event.start_beat, is_locked=True)
    second = replace(
        event,
        start_beat=at_beat,
        duration=event.end_beat - at_beat,
        candidates=(),
        source=ChordSource.MANUAL,
        is_locked=True,
        symbol=event.symbol,
    )
    events = list(analysis.events)
    events[index : index + 1] = [first, second]
    split = replace(analysis, events=tuple(events))
    revision, _ = _current(store, song_id)
    return _save(store, song_id, revision["id"], split, previous=row)


def restore_window(
    store: Store, song_id: str, index: int
) -> tuple[dict[str, Any], ChordAnalysis]:
    row, analysis = load_analysis(store, song_id)
    revision, score = _current(store, song_id)
    automatic = analysis_from_score(score) or analyze_chords(score, split_two_chord_bars=True)
    if len(automatic.events) != len(analysis.events):
        raise ChordEditError(
            "the automatic analysis has a different window layout after a split; "
            "use restore-all instead"
        )
    if not 0 <= index < len(analysis.events):
        raise ChordEditError(f"chord index {index} is outside the current windows")
    restored = restore_auto(analysis, automatic, index)
    return _save(store, song_id, revision["id"], restored, previous=row)


def restore_all(
    store: Store, song_id: str
) -> tuple[dict[str, Any], ChordAnalysis]:
    row, _ = load_analysis(store, song_id)
    revision, score = _current(store, song_id)
    automatic = analysis_from_score(score) or analyze_chords(score, split_two_chord_bars=True)
    source = "printed" if any(
        event.source is ChordSource.PRINTED for event in automatic.events
    ) else "inferred"
    return _save(store, song_id, revision["id"], automatic, previous=row, source=source)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def arrangement_out(
    arrangement: dict[str, Any],
    *,
    midi_path: Path | None = None,
    wav_path: Path | None = None,
) -> dict[str, Any]:
    config = json.loads(arrangement.get("config_json") or "{}")
    return {
        "id": arrangement["id"],
        "song_id": arrangement["song_id"],
        "score_revision_id": arrangement["score_revision_id"],
        "chord_analysis_id": arrangement["chord_analysis_id"],
        "pattern": arrangement["pattern"],
        "tempo": arrangement["tempo"],
        "status": arrangement["status"],
        "engine_version": arrangement["engine_version"],
        "config": config,
        "score": config.get("score_summary", {}),
        "midi_path": str(midi_path) if midi_path else None,
        "wav_path": str(wav_path) if wav_path else None,
        "created_at": arrangement["created_at"],
    }


def list_arrangements(store: Store, song_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent arrangement versions with their persisted score summary."""
    items: list[dict[str, Any]] = []
    for row in store.list_arrangements(song_id, limit=limit):
        midi_path = None
        wav_path = None
        if row.get("midi_asset_id"):
            asset = store.get_asset(row["midi_asset_id"])
            midi_path = Path(asset["path"]) if asset else None
        if row.get("wav_asset_id"):
            asset = store.get_asset(row["wav_asset_id"])
            wav_path = Path(asset["path"]) if asset else None
        items.append(arrangement_out(row, midi_path=midi_path, wav_path=wav_path))
    return items


def delete_arrangement(store: Store, arrangement_id: str) -> dict[str, Any]:
    """Delete an arrangement row and remove its unreferenced MIDI/WAV files from disk."""
    deleted = store.delete_arrangement(arrangement_id)
    if deleted is None:
        raise ChordEditError("arrangement not found")
    removed_files: list[str] = []
    for asset in deleted.get("removed_assets", []):
        path = Path(asset["path"])
        try:
            if path.is_file():
                path.unlink()
                removed_files.append(str(path))
        except OSError:
            pass
    return {"deleted": True, "id": arrangement_id, "removed_files": removed_files}


def render_arrangement(
    store: Store,
    song_id: str,
    *,
    pattern: str = "arpeggio",
    tempo: float | None = None,
    intro_bars: int = 4,
    outro_bars: int = 4,
    body_repeats: int = 1,
    song_sections: bool = False,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
    interlude_development: str = "quote",
    trim_tail: bool = False,
    render_audio: bool = True,
    transpose_semitones: int = 0,
    target_key: str | None = None,
    soundfont: str | Path | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    gain: float = DEFAULT_GAIN,
    normalize: bool = True,
    asset_root: str | Path | None = None,
) -> dict[str, Any]:
    if pattern not in ("block", "arpeggio", "bass_chord", "texture"):
        raise ChordEditError(f"unsupported accompaniment pattern {pattern!r}")
    if tempo is not None and tempo <= 0:
        raise ChordEditError("tempo must be > 0")
    if melody_mode not in ("throughout", "guide"):
        raise ChordEditError("melody_mode must be 'throughout' or 'guide'")
    try:
        profile = get_emotion(emotion)
    except ValueError as exc:
        raise ChordEditError(str(exc)) from exc
    revision, score = _current(store, song_id)
    stored_segments = store.get_segments(song_id)
    if stored_segments is not None:
        score = replace(score, metadata={**score.metadata, "segments": stored_segments})
    row, analysis = load_analysis(store, song_id)
    original_key = score.key
    try:
        resolved_semitones, resolved_key, _fifths = resolve_transpose(
            original_key, target_key=target_key, transpose_semitones=transpose_semitones
        )
    except ValueError as exc:
        raise ChordEditError(str(exc)) from exc
    if resolved_semitones != 0 or resolved_key != original_key:
        score = transpose_score(score, resolved_semitones, target_key=resolved_key)
        analysis = transpose_chord_analysis(analysis, resolved_semitones, target_key=resolved_key)
    arrangement_score = build_score_from_analysis(
        score,
        analysis,
        pattern=pattern,
        intro_bars=intro_bars,
        outro_bars=outro_bars,
        body_repeats=body_repeats,
        song_sections=song_sections,
        tempo=tempo,
        expression=expression,
        melody_mode=melody_mode,
        emotion=emotion,
        motif_sections=motif_sections,
        global_density=global_density,
        interlude_bars=interlude_bars,
        interlude_development=interlude_development,
    )
    root = Path(asset_root) if asset_root else DEFAULT_ASSET_ROOT
    out_dir = root / song_id
    (out_dir / "midi").mkdir(parents=True, exist_ok=True)
    (out_dir / "audio").mkdir(parents=True, exist_ok=True)

    from backend.music.transition_engine import extract_melody_notes

    melody_spans = [
        {
            "pitch": note.pitch,
            "start_beat": round(note.start_beat, 4),
            "end_beat": round(note.end_beat, 4),
            "role": note.role,
        }
        for note in extract_melody_notes(arrangement_score)
    ]

    score_summary = {
        "total_bars": arrangement_score.total_bars,
        "total_beats": arrangement_score.total_beats,
        "duration_seconds": round(arrangement_score.duration_seconds, 3),
        "note_count": len(arrangement_score.all_notes),
        "bar_beats": arrangement_score.bar_beats,
        "sections": [
            {"name": section.name, "start_bar": section.start_bar, "end_bar": section.end_bar}
            for section in arrangement_score.sections
            if section.end_bar >= section.start_bar
        ],
        "segments": normalize_segments(
            arrangement_score, arrangement_score.metadata.get("segments", [])
        ),
        "melody_spans": melody_spans,
        "lyric_alignments": list(score.metadata.get("lyric_alignments") or []),
        "phrase_boundaries": list(score.metadata.get("phrase_boundaries") or []),
        "expression": bool(arrangement_score.metadata.get("expression", False)),
        "melody_mode": arrangement_score.metadata.get("melody_mode", "throughout"),
        "motif_sections": bool(arrangement_score.metadata.get("motif_sections", False)),
        "global_density": bool(arrangement_score.metadata.get("global_density", False)),
        "interlude_bars": int(arrangement_score.arrangement.interlude_bars),
        "interlude_development": interlude_development,
        "key": arrangement_score.key,
        "original_key": original_key,
        "transpose_semitones": resolved_semitones,
        "timeline": arrangement_score.timeline().as_dict(),
        "global_plan": arrangement_score.metadata.get("global_plan"),
    }
    config = {
        "pattern": pattern,
        "key": arrangement_score.key,
        "original_key": original_key,
        "transpose_semitones": resolved_semitones,
        "tempo": arrangement_score.tempo,
        "intro_bars": intro_bars,
        "outro_bars": outro_bars,
        "body_repeats": body_repeats,
        "song_sections": song_sections,
        "expression": expression,
        "melody_mode": melody_mode,
        "emotion": emotion,
        "emotion_label": profile.label,
        "motif_sections": motif_sections,
        "global_density": global_density,
        "interlude_bars": interlude_bars,
        "interlude_development": interlude_development,
        "recommended_tempo": profile.recommended_tempo,
        "tempo_source": tempo_source(profile, tempo),
        "soundfont": str(soundfont) if soundfont else None,
        "sample_rate": sample_rate,
        "gain": gain,
        "normalize": normalize,
        "trim_tail": trim_tail,
        "score_summary": score_summary,
    }
    arrangement = store.add_arrangement(
        song_id,
        revision["id"],
        chord_analysis_id=row["id"],
        config=config,
        pattern=pattern,
        tempo=arrangement_score.tempo,
        engine_version=ENGINE_VERSION,
    )
    midi_path = out_dir / "midi" / f"{arrangement['id']}.mid"
    write_midi(arrangement_score, midi_path)
    midi_asset = store.add_asset(
        song_id,
        "midi",
        str(midi_path),
        content_type="audio/midi",
        size_bytes=midi_path.stat().st_size,
        sha256=_sha256(midi_path),
        meta={
            "arrangement_id": arrangement["id"],
            "score_revision_id": revision["id"],
            "chord_analysis_id": row["id"],
            "pattern": pattern,
            "engine_version": ENGINE_VERSION,
        },
    )
    wav_path: Path | None = None
    wav_asset: dict[str, Any] | None = None
    if render_audio:
        wav_path = out_dir / "audio" / f"{arrangement['id']}.wav"
        result = render_midi_to_wav(
            midi_path,
            wav_path,
            soundfont=soundfont,
            sample_rate=sample_rate,
            gain=gain,
            normalize=normalize,
            trim_to_seconds=arrangement_score.duration_seconds if trim_tail else None,
        )
        verify_expected_duration(result.info, arrangement_score.duration_seconds, tolerance=1.0)
        wav_asset = store.add_asset(
            song_id,
            "audio",
            str(wav_path),
            content_type="audio/wav",
            size_bytes=wav_path.stat().st_size,
            sha256=_sha256(wav_path),
            meta={
                "arrangement_id": arrangement["id"],
                "sample_rate": result.info.sample_rate,
                "duration_seconds": result.info.duration_seconds,
                "peak": result.info.peak,
                "rms": result.info.rms,
            },
        )
    arrangement = store.update_arrangement(
        arrangement["id"],
        status="ready",
        midi_asset_id=midi_asset["id"],
        wav_asset_id=wav_asset["id"] if wav_asset else None,
        engine_version=ENGINE_VERSION,
    )
    out = arrangement_out(arrangement, midi_path=midi_path, wav_path=wav_path)
    out["midi_asset_id"] = midi_asset["id"]
    out["wav_asset_id"] = wav_asset["id"] if wav_asset else None
    out["score"] = score_summary
    return out
