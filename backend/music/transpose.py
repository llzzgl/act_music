"""Key transposition helpers for SongScore and ChordAnalysis.

Supports transposing melodies, chord progressions, and key signatures by
semitones or to a target key (e.g. within 3 sharps / 3 flats: Eb, Bb, F, C, G,
D, A) before arrangement generation and MIDI/WAV rendering.
"""

from __future__ import annotations

from dataclasses import replace

from backend.models.chord_event import ChordAnalysis, ChordCandidate, ChordEvent
from backend.models.song_score import (
    Chord,
    KeySignatureEvent,
    MusicNote,
    QUALITY_SYMBOLS,
    SongScore,
    Track,
    with_measure_notes,
)
from backend.music.theory import (
    CHORD_INTERVALS,
    PITCH_CLASS_NAMES,
    chord_bass_pc,
    key_fifths,
    parse_key_name,
)

FLAT_PITCH_CLASS_NAMES: tuple[str, ...] = (
    "C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B",
)

# Keys within three flats to three sharps (-3..+3 fifths).
THREE_ACCIDENTAL_MAJOR_KEYS: tuple[tuple[int, str, str], ...] = (
    (-3, "Eb major", "3降 · 1=E♭"),
    (-2, "Bb major", "2降 · 1=B♭"),
    (-1, "F major", "1降 · 1=F"),
    (0, "C major", "无升降 · 1=C"),
    (1, "G major", "1升 · 1=G"),
    (2, "D major", "2升 · 1=D"),
    (3, "A major", "3升 · 1=A"),
)


def pitch_class_name(pc: int, *, prefer_flat: bool = False) -> str:
    idx = int(pc) % 12
    return FLAT_PITCH_CLASS_NAMES[idx] if prefer_flat else PITCH_CLASS_NAMES[idx]


def format_key_name(tonic_pc: int, mode: str, *, fifths: int | None = None) -> str:
    resolved_fifths = key_fifths(tonic_pc, mode) if fifths is None else fifths
    prefer_flat = resolved_fifths < 0
    return f"{pitch_class_name(tonic_pc, prefer_flat=prefer_flat)} {mode}"


def format_chord_symbol(
    root_pc: int,
    quality: str,
    inversion: int = 0,
    bass_pc: int | None = None,
    *,
    prefer_flat: bool = False,
) -> str:
    if quality not in QUALITY_SYMBOLS:
        raise ValueError(f"unsupported chord quality {quality!r}")
    base = f"{pitch_class_name(root_pc, prefer_flat=prefer_flat)}{QUALITY_SYMBOLS[quality]}"
    if bass_pc is not None:
        return f"{base}/{pitch_class_name(bass_pc, prefer_flat=prefer_flat)}"
    if inversion > 0 and inversion < len(CHORD_INTERVALS[quality]):
        inv_bass = chord_bass_pc(root_pc, quality, inversion)
        return f"{base}/{pitch_class_name(inv_bass, prefer_flat=prefer_flat)}"
    return base


def resolve_transpose(
    original_key: str,
    *,
    target_key: str | None = None,
    transpose_semitones: int = 0,
) -> tuple[int, str, int]:
    """Resolve ``(semitones, target_key_label, target_fifths)`` for an arrangement."""
    orig_tonic, orig_mode = parse_key_name(original_key)
    semitones = int(transpose_semitones)
    if not -12 <= semitones <= 12:
        raise ValueError(f"transpose_semitones must be -12..12, got {semitones}")

    if target_key and target_key.strip():
        t_tonic, t_mode = parse_key_name(target_key)
        # Preserve original mode unless the caller explicitly specified minor/major.
        lowered = target_key.strip().lower()
        if not any(tag in lowered for tag in ("minor", "min", "major", "maj")) and not lowered.endswith("m"):
            t_mode = orig_mode
        if semitones == 0:
            delta = (t_tonic - orig_tonic) % 12
            if delta > 6:
                delta -= 12
            semitones = delta
        else:
            if (orig_tonic + semitones) % 12 != t_tonic:
                raise ValueError(
                    f"transpose_semitones ({semitones}) does not match target_key ({target_key})"
                )
        fifths = key_fifths(t_tonic, t_mode)
        return semitones, format_key_name(t_tonic, t_mode, fifths=fifths), fifths

    new_tonic = (orig_tonic + semitones) % 12
    fifths = key_fifths(new_tonic, orig_mode)
    return semitones, format_key_name(new_tonic, orig_mode, fifths=fifths), fifths


def _shift_note(note: MusicNote, semitones: int) -> MusicNote:
    new_pitch = note.pitch + semitones
    if not 0 <= new_pitch <= 127:
        raise ValueError(
            f"transposing pitch {note.pitch} by {semitones:+d} semitones "
            f"leaves MIDI range 0..127 ({new_pitch})"
        )
    return replace(note, pitch=new_pitch)


def transpose_score(
    score: SongScore,
    semitones: int,
    *,
    target_key: str | None = None,
) -> SongScore:
    """Return a transposed copy of ``score`` (notes, chords, and key signature)."""
    semitones, resolved_key, resolved_fifths = resolve_transpose(
        score.key, target_key=target_key, transpose_semitones=semitones
    )
    if semitones == 0 and resolved_key == score.key:
        return score

    prefer_flat = resolved_fifths < 0
    transposed_notes = tuple(_shift_note(note, semitones) for note in score.notes)
    transposed_measures = (
        with_measure_notes(score.measures, transposed_notes)
        if score.measures and score.notes
        else score.measures
    )
    transposed_tracks = tuple(
        Track(
            index=track.index,
            name=track.name,
            program=track.program,
            hand=track.hand,
            notes=tuple(_shift_note(note, semitones) for note in track.notes),
            control_changes=track.control_changes,
        )
        for track in score.tracks
    )
    transposed_chords = tuple(
        Chord(
            symbol=format_chord_symbol(
                (chord.root_pc + semitones) % 12,
                chord.quality,
                bass_pc=None if chord.bass_pc is None else (chord.bass_pc + semitones) % 12,
                prefer_flat=prefer_flat,
            ),
            root_pc=(chord.root_pc + semitones) % 12,
            quality=chord.quality,
            start_beat=chord.start_beat,
            duration=chord.duration,
            bass_pc=None if chord.bass_pc is None else (chord.bass_pc + semitones) % 12,
        )
        for chord in score.chords
    )
    if score.key_signature_events:
        transposed_key_events = tuple(
            KeySignatureEvent(
                beat=event.beat,
                tonic=(event.tonic + semitones) % 12,
                mode=event.mode,
                fifths=key_fifths((event.tonic + semitones) % 12, event.mode),
            )
            for event in score.key_signature_events
        )
    else:
        t_tonic, t_mode = parse_key_name(resolved_key)
        transposed_key_events = (
            KeySignatureEvent(
                beat=0.0,
                tonic=t_tonic,
                mode=t_mode,
                fifths=resolved_fifths,
            ),
        )

    metadata = dict(score.metadata)
    if metadata.get("chord_grid"):
        new_grid = []
        for item in metadata["chord_grid"]:
            new_root = (int(item["root_pc"]) + semitones) % 12
            new_bass = (
                None if item.get("bass_pc") is None else (int(item["bass_pc"]) + semitones) % 12
            )
            inv = int(item.get("inversion", 0))
            qual = str(item["quality"])
            new_grid.append(
                {
                    **item,
                    "root_pc": new_root,
                    "bass_pc": new_bass,
                    "symbol": format_chord_symbol(
                        new_root, qual, inv, new_bass, prefer_flat=prefer_flat
                    ),
                }
            )
        metadata["chord_grid"] = new_grid
    metadata["transposed_semitones"] = semitones
    metadata["original_key"] = score.key
    metadata["target_key"] = resolved_key

    transposed = replace(
        score,
        key=resolved_key,
        key_signature=resolved_key,
        tonal_center=resolved_key,
        notes=transposed_notes,
        measures=transposed_measures,
        tracks=transposed_tracks,
        chords=transposed_chords,
        key_signature_events=transposed_key_events,
        metadata=metadata,
    )
    transposed.validate()
    return transposed


def transpose_chord_analysis(
    analysis: ChordAnalysis,
    semitones: int,
    *,
    target_key: str | None = None,
) -> ChordAnalysis:
    """Return a transposed copy of ``analysis`` aligned with the target key."""
    semitones, resolved_key, resolved_fifths = resolve_transpose(
        analysis.key_signature, target_key=target_key, transpose_semitones=semitones
    )
    if semitones == 0 and resolved_key == analysis.key_signature:
        return analysis

    prefer_flat = resolved_fifths < 0
    events: list[ChordEvent] = []
    for event in analysis.events:
        new_root = (event.root_pc + semitones) % 12
        new_bass = None if event.bass_pc is None else (event.bass_pc + semitones) % 12
        new_candidates = tuple(
            ChordCandidate(
                root_pc=(cand.root_pc + semitones) % 12,
                quality=cand.quality,
                score=cand.score,
                bass_pc=None if cand.bass_pc is None else (cand.bass_pc + semitones) % 12,
                inversion=cand.inversion,
                symbol=format_chord_symbol(
                    (cand.root_pc + semitones) % 12,
                    cand.quality,
                    cand.inversion,
                    None if cand.bass_pc is None else (cand.bass_pc + semitones) % 12,
                    prefer_flat=prefer_flat,
                ),
            )
            for cand in event.candidates
        )
        events.append(
            ChordEvent(
                root_pc=new_root,
                quality=event.quality,
                start_beat=event.start_beat,
                duration=event.duration,
                bass_pc=new_bass,
                inversion=event.inversion,
                symbol=format_chord_symbol(
                    new_root,
                    event.quality,
                    event.inversion,
                    new_bass,
                    prefer_flat=prefer_flat,
                ),
                confidence=event.confidence,
                source=event.source,
                is_locked=event.is_locked,
                candidates=new_candidates,
            )
        )
    return ChordAnalysis(
        key_signature=resolved_key,
        tonal_center=resolved_key,
        events=tuple(events),
        warnings=analysis.warnings,
    )
