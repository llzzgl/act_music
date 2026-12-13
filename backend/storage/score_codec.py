"""JSON serialisation for :class:`SongScore` v2.

The codec is the single persistence format for score revisions.  It keeps every
musical field explicit instead of relying on ``dataclasses.asdict`` so that a
stored revision stays readable and stable across refactors.
"""

from __future__ import annotations

from typing import Any

from backend.models.song_score import (
    ArrangementConfig,
    Chord,
    ControlChange,
    Hand,
    KeySignatureEvent,
    Measure,
    MusicNote,
    Part,
    Rest,
    Section,
    SongScore,
    TempoMark,
    TieState,
    TimeSignature,
    TimeSignatureEvent,
    Track,
)

FORMAT = "songscore"
VERSION = 2


def score_to_dict(score: SongScore) -> dict[str, Any]:
    """Return a JSON-safe dict for ``score``."""
    return {
        "format": FORMAT,
        "version": VERSION,
        "song_id": score.song_id,
        "title": score.title,
        "key": score.key,
        "tempo": score.tempo,
        "time_signature": _time_signature_to_dict(score.time_signature),
        "tempo_map": [{"beat": mark.beat, "bpm": mark.bpm} for mark in score.tempo_map],
        "measures": [_measure_to_dict(measure) for measure in score.measures],
        "sections": [
            {"name": section.name, "start_bar": section.start_bar, "end_bar": section.end_bar}
            for section in score.sections
        ],
        "chords": [_chord_to_dict(chord) for chord in score.chords],
        "tracks": [_track_to_dict(track) for track in score.tracks],
        "arrangement": _arrangement_to_dict(score.arrangement),
        "metadata": _json_safe(score.metadata),
        "notes": [_note_to_dict(note) for note in score.notes],
        "rests": [_rest_to_dict(rest) for rest in score.rests],
        "parts": [
            {"part_id": part.part_id, "name": part.name, "staff_ids": list(part.staff_ids)}
            for part in score.parts
        ],
        "key_signature_events": [
            {"beat": event.beat, "tonic": event.tonic, "mode": event.mode, "fifths": event.fifths}
            for event in score.key_signature_events
        ],
        "time_signature_events": [
            {"beat": event.beat, "time_signature": _time_signature_to_dict(event.time_signature)}
            for event in score.time_signature_events
        ],
        "key_signature": score.key_signature,
        "tonal_center": score.tonal_center,
    }


def score_from_dict(data: dict[str, Any]) -> SongScore:
    """Rebuild a :class:`SongScore` from :func:`score_to_dict` output."""
    if data.get("format") != FORMAT:
        raise ValueError(f"unsupported score format: {data.get('format')!r}")
    if int(data.get("version", 0)) != VERSION:
        raise ValueError(f"unsupported score version: {data.get('version')!r}")
    return SongScore(
        song_id=str(data["song_id"]),
        title=str(data.get("title", "")),
        key=str(data.get("key", "C major")),
        tempo=float(data.get("tempo", 120.0)),
        time_signature=_time_signature_from_dict(data["time_signature"]),
        tempo_map=tuple(
            TempoMark(beat=float(item["beat"]), bpm=float(item["bpm"]))
            for item in data.get("tempo_map", ())
        ),
        measures=tuple(_measure_from_dict(item) for item in data.get("measures", ())),
        sections=tuple(
            Section(
                name=str(item["name"]),
                start_bar=int(item["start_bar"]),
                end_bar=int(item["end_bar"]),
            )
            for item in data.get("sections", ())
        ),
        chords=tuple(_chord_from_dict(item) for item in data.get("chords", ())),
        tracks=tuple(_track_from_dict(item) for item in data.get("tracks", ())),
        arrangement=_arrangement_from_dict(data["arrangement"]),
        metadata=dict(data.get("metadata") or {}),
        notes=tuple(_note_from_dict(item) for item in data.get("notes", ())),
        rests=tuple(_rest_from_dict(item) for item in data.get("rests", ())),
        parts=tuple(
            Part(
                part_id=str(item["part_id"]),
                name=str(item["name"]),
                staff_ids=tuple(int(staff) for staff in item.get("staff_ids", (1,))),
            )
            for item in data.get("parts", ())
        ),
        key_signature_events=tuple(
            KeySignatureEvent(
                beat=float(item["beat"]),
                tonic=int(item["tonic"]),
                mode=str(item["mode"]),
                fifths=int(item.get("fifths", 0)),
            )
            for item in data.get("key_signature_events", ())
        ),
        time_signature_events=tuple(
            TimeSignatureEvent(
                beat=float(item["beat"]),
                time_signature=_time_signature_from_dict(item["time_signature"]),
            )
            for item in data.get("time_signature_events", ())
        ),
        key_signature=data.get("key_signature"),
        tonal_center=data.get("tonal_center"),
    )


def _note_to_dict(note: MusicNote) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "pitch": note.pitch,
        "start_beat": note.start_beat,
        "duration": note.duration,
        "velocity": note.velocity,
        "voice": note.voice,
        "part_id": note.part_id,
        "staff_id": note.staff_id,
        "voice_id": note.voice_id,
        "tie": note.tie.value,
        "role": note.role,
        "source": note.source,
    }
    if note.fermata:
        payload["fermata"] = True
    return payload


def _note_from_dict(data: dict[str, Any]) -> MusicNote:
    return MusicNote(
        pitch=int(data["pitch"]),
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        velocity=int(data.get("velocity", 80)),
        voice=int(data.get("voice", 0)),
        part_id=str(data.get("part_id", "P1")),
        staff_id=int(data.get("staff_id", 1)),
        voice_id=int(data.get("voice_id", 1)),
        tie=TieState.parse(data.get("tie")),
        role=str(data.get("role", "unknown")),
        source=str(data.get("source", "score")),
        fermata=bool(data.get("fermata", False)),
    )


def _rest_to_dict(rest: Rest) -> dict[str, Any]:
    return {
        "start_beat": rest.start_beat,
        "duration": rest.duration,
        "part_id": rest.part_id,
        "staff_id": rest.staff_id,
        "voice_id": rest.voice_id,
    }


def _rest_from_dict(data: dict[str, Any]) -> Rest:
    return Rest(
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        part_id=str(data.get("part_id", "P1")),
        staff_id=int(data.get("staff_id", 1)),
        voice_id=int(data.get("voice_id", 1)),
    )


def _measure_to_dict(measure: Measure) -> dict[str, Any]:
    return {
        "measure_number": measure.measure_number,
        "start_beat": measure.start_beat,
        "duration": measure.duration,
        "notes": [_note_to_dict(note) for note in measure.notes],
        "source_measure_number": measure.source_measure_number,
        "time_signature": (
            _time_signature_to_dict(measure.time_signature) if measure.time_signature else None
        ),
    }


def _measure_from_dict(data: dict[str, Any]) -> Measure:
    signature = data.get("time_signature")
    return Measure(
        measure_number=int(data["measure_number"]),
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        notes=tuple(_note_from_dict(item) for item in data.get("notes", ())),
        source_measure_number=(
            int(data["source_measure_number"])
            if data.get("source_measure_number") is not None
            else None
        ),
        time_signature=_time_signature_from_dict(signature) if signature else None,
    )


def _chord_to_dict(chord: Chord) -> dict[str, Any]:
    return {
        "symbol": chord.symbol,
        "root_pc": chord.root_pc,
        "quality": chord.quality,
        "start_beat": chord.start_beat,
        "duration": chord.duration,
        "bass_pc": chord.bass_pc,
    }


def _chord_from_dict(data: dict[str, Any]) -> Chord:
    return Chord(
        symbol=str(data["symbol"]),
        root_pc=int(data["root_pc"]),
        quality=str(data["quality"]),
        start_beat=float(data["start_beat"]),
        duration=float(data["duration"]),
        bass_pc=int(data["bass_pc"]) if data.get("bass_pc") is not None else None,
    )


def _track_to_dict(track: Track) -> dict[str, Any]:
    return {
        "index": track.index,
        "name": track.name,
        "program": track.program,
        "hand": track.hand.value,
        "notes": [_note_to_dict(note) for note in track.notes],
        "control_changes": [
            {
                "beat": event.beat,
                "controller": event.controller,
                "value": event.value,
            }
            for event in track.control_changes
        ],
    }


def _track_from_dict(data: dict[str, Any]) -> Track:
    return Track(
        index=int(data["index"]),
        name=str(data["name"]),
        program=int(data.get("program", 0)),
        hand=Hand(str(data.get("hand", "right"))),
        notes=tuple(_note_from_dict(item) for item in data.get("notes", ())),
        control_changes=tuple(
            ControlChange(
                beat=float(item["beat"]),
                controller=int(item["controller"]),
                value=int(item["value"]),
            )
            for item in data.get("control_changes", ())
        ),
    )


def _arrangement_to_dict(config: ArrangementConfig) -> dict[str, Any]:
    return {
        "pattern": config.pattern,
        "intro_bars": config.intro_bars,
        "body_bars": config.body_bars,
        "interlude_bars": config.interlude_bars,
        "outro_bars": config.outro_bars,
        "right_hand_octave": config.right_hand_octave,
        "left_hand_octave": config.left_hand_octave,
        "final_bass_octave": config.final_bass_octave,
        "velocity": config.velocity,
        "program": config.program,
        "expression": config.expression,
        "melody_mode": config.melody_mode,
        "emotion": config.emotion,
    }


def _arrangement_from_dict(data: dict[str, Any]) -> ArrangementConfig:
    return ArrangementConfig(
        pattern=str(data.get("pattern", "none")),
        intro_bars=int(data.get("intro_bars", 0)),
        body_bars=int(data.get("body_bars", 0)),
        interlude_bars=int(data.get("interlude_bars", 0)),
        outro_bars=int(data.get("outro_bars", 0)),
        right_hand_octave=int(data.get("right_hand_octave", 4)),
        left_hand_octave=int(data.get("left_hand_octave", 3)),
        final_bass_octave=int(data.get("final_bass_octave", 2)),
        velocity=int(data.get("velocity", 80)),
        program=int(data.get("program", 0)),
        expression=bool(data.get("expression", True)),
        melody_mode=str(data.get("melody_mode", "throughout")),
        emotion=str(data.get("emotion", "neutral")),
    )


def _time_signature_to_dict(signature: TimeSignature) -> dict[str, int]:
    return {"numerator": signature.numerator, "denominator": signature.denominator}


def _time_signature_from_dict(data: dict[str, Any]) -> TimeSignature:
    return TimeSignature(numerator=int(data["numerator"]), denominator=int(data["denominator"]))


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        return _json_safe(as_dict())
    return str(value)
