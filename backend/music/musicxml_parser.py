"""MusicXML -> :class:`SongScore` parser built on music21.

The parser is intentionally independent from arranging: it keeps minor keys,
odd measure numbering, rests, ties and tempo changes even when later modules
cannot use them yet (AGENTS.md phase-2 plan).

All positions are converted to **absolute quarter-note beats from the score
start** with ``element.getOffsetInHierarchy(score)``. Music21 offsets are
relative to their containing stream (Measure, Voice, Part, ...), so calling
``element.offset`` directly would silently produce local positions.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import music21
from music21 import chord as m21chord
from music21 import converter, freezeThaw, meter, stream, tempo
from music21 import key as m21key

from backend.models.song_score import (
    EPS,
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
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
    with_measure_notes,
)
from backend.music.theory import PITCH_CLASS_NAMES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "storage" / "worktmp" / "music21"

DEFAULT_TEMPO = 120.0
DEFAULT_TIME_SIGNATURE = TimeSignature(4, 4)


@dataclass(frozen=True)
class ParseStatistics:
    """Counts that let callers judge how much music was actually read."""

    part_count: int = 0
    measure_count: int = 0
    note_count: int = 0
    rest_count: int = 0
    tied_note_count: int = 0
    duration_beats: float = 0.0


@dataclass(frozen=True)
class MusicXMLParseResult:
    """Parse outcome: the score plus explicit warnings and errors.

    ``song_score`` is ``None`` only when the file could not be read at all.
    Unsupported musical details are warnings, never silent drops.
    """

    song_score: SongScore | None = None
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    statistics: ParseStatistics = field(default_factory=ParseStatistics)


def parse_musicxml(
    path: str | Path,
    *,
    song_id: str | None = None,
) -> MusicXMLParseResult:
    """Parse ``path`` into a :class:`SongScore` plus diagnostics."""
    source = Path(path)
    if not source.is_file():
        return MusicXMLParseResult(errors=(f"MusicXML file not found: {source}",))

    _configure_music21_cache()
    try:
        parsed = converter.parse(str(source))
    except Exception as exc:  # noqa: BLE001 - music21 raises several exception types
        return MusicXMLParseResult(
            errors=(f"music21 could not parse {source.name}: {exc}",)
        )

    warnings: list[str] = []
    errors: list[str] = []

    part_groups = _part_groups(parsed, warnings)
    parts = tuple(
        Part(part_id=base_id, name=name, staff_ids=tuple(sorted(staff_ids)))
        for base_id, name, staff_ids in part_groups
    )

    measures = _measures(parsed)
    if not measures:
        return MusicXMLParseResult(
            errors=("MusicXML contains no measures",),
            warnings=tuple(warnings),
        )

    time_signature_events = _time_signature_events(parsed, measures, warnings)
    key_signature_events = _key_signature_events(parsed, warnings)
    tempo_map = _tempo_map(parsed, warnings)
    notes, rests = _notes_and_rests(parsed, warnings)
    warnings.extend(_tie_warnings(notes))

    measures = with_measure_notes(measures, notes)
    time_signature = time_signature_events[0].time_signature

    score = SongScore(
        song_id=song_id or f"musicxml-{source.stem}",
        title=_title(parsed, source),
        key=_key_label(key_signature_events[0]),
        tempo=tempo_map[0].bpm,
        time_signature=time_signature,
        tempo_map=tempo_map,
        measures=measures,
        sections=(Section(name="song", start_bar=1, end_bar=len(measures)),),
        chords=(),
        tracks=(),
        arrangement=ArrangementConfig(
            pattern="none",
            intro_bars=0,
            body_bars=len(measures),
            outro_bars=0,
        ),
        notes=tuple(notes),
        rests=tuple(rests),
        parts=parts,
        key_signature_events=key_signature_events,
        time_signature_events=time_signature_events,
        metadata={
            "source": "musicxml",
            "source_path": str(source.resolve()),
            "music21_version": music21.__version__,
        },
    )
    try:
        score.validate()
    except ValueError as exc:
        errors.append(f"parsed score is inconsistent: {exc}")

    statistics = ParseStatistics(
        part_count=len(parts),
        measure_count=len(measures),
        note_count=len(notes),
        rest_count=len(rests),
        tied_note_count=sum(1 for note in notes if note.tie is not TieState.NONE),
        duration_beats=round(score.total_beats, 6),
    )
    return MusicXMLParseResult(
        song_score=score if not errors else None,
        warnings=tuple(warnings),
        errors=tuple(errors),
        statistics=statistics,
    )


# ---------------------------------------------------------------- cache setup
def _configure_music21_cache() -> None:
    """Point music21's parse cache at the workspace.

    music21 writes freezeThaw pickles into the OS temp directory, which the DSH
    sandbox denies. ``environment.set`` is also unusable because it persists to
    the user profile, so the runtime environment object is patched directly.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    freezeThaw.environLocal["directoryScratch"] = str(CACHE_DIR)


# ---------------------------------------------------------------- structure
def _split_part(part: stream.Stream) -> tuple[str, int]:
    """Return ``(part_id, staff_number)``; music21 splits grand staves."""
    part_id = str(part.id)
    marker = "-Staff"
    if marker in part_id:
        base, _, staff_text = part_id.rpartition(marker)
        if base and staff_text.isdigit():
            return base, int(staff_text)
    return part_id or "P1", 1


def _part_groups(parsed: stream.Score, warnings: list[str]) -> list[tuple[str, str, set[int]]]:
    """Group ``PartStaff`` objects that belong to the same notated part."""
    groups: dict[str, dict[str, object]] = {}
    order: list[str] = []
    for part in parsed.parts:
        base_id, staff = _split_part(part)
        if base_id not in groups:
            name = getattr(part, "partName", None) or base_id
            groups[base_id] = {"name": str(name), "staves": set()}
            order.append(base_id)
        groups[base_id]["staves"].add(staff)
    if not groups:
        warnings.append("no parts found in the MusicXML file")
    return [
        (base_id, str(groups[base_id]["name"]), groups[base_id]["staves"])  # type: ignore[arg-type]
        for base_id in order
    ]


def _measures(parsed: stream.Score) -> tuple[Measure, ...]:
    """Read bar windows from the first part (all parts share the timeline)."""
    first_part = parsed.parts[0]
    raw_measures = sorted(
        first_part.getElementsByClass(stream.Measure),
        key=lambda measure: measure.getOffsetInHierarchy(parsed),
    )
    measures: list[Measure] = []
    for index, raw in enumerate(raw_measures):
        start = float(raw.getOffsetInHierarchy(parsed))
        duration = float(raw.duration.quarterLength)
        number = raw.number
        try:
            source_number = int(number)
        except (TypeError, ValueError):
            source_number = None
        measures.append(
            Measure(
                measure_number=index + 1,
                start_beat=start,
                duration=duration if duration > EPS else DEFAULT_TIME_SIGNATURE.bar_beats,
                source_measure_number=source_number,
                time_signature=_measure_time_signature(raw),
            )
        )
    return tuple(measures)


def _measure_time_signature(measure: stream.Measure) -> TimeSignature | None:
    signature = measure.timeSignature
    if signature is None:
        return None
    return TimeSignature(int(signature.numerator), int(signature.denominator))


# ---------------------------------------------------------------- events
def _event_offset(parsed: stream.Score, element: stream.Music21Object) -> float:
    return float(element.getOffsetInHierarchy(parsed))


def _time_signature_events(
    parsed: stream.Score,
    measures: Sequence[Measure],
    warnings: list[str],
) -> tuple[TimeSignatureEvent, ...]:
    raw: list[tuple[float, TimeSignature]] = []
    for signature in parsed.recurse().getElementsByClass(meter.TimeSignature):
        raw.append(
            (
                _event_offset(parsed, signature),
                TimeSignature(int(signature.numerator), int(signature.denominator)),
            )
        )
    events = _dedupe_events(raw, lambda value: (value.numerator, value.denominator))
    if not events:
        warnings.append("no time signature found; assuming 4/4")
        events = [(0.0, DEFAULT_TIME_SIGNATURE)]
    elif events[0][0] > EPS:
        warnings.append("first time signature does not start at beat 0; assuming 4/4 there")
        events.insert(0, (0.0, DEFAULT_TIME_SIGNATURE))
    if len(events) > 1 and len(measures) == 1:
        warnings.append("multiple time signatures in a single-measure score")
    return tuple(TimeSignatureEvent(beat=beat, time_signature=value) for beat, value in events)


def _key_signature_events(
    parsed: stream.Score,
    warnings: list[str],
) -> tuple[KeySignatureEvent, ...]:
    raw: list[tuple[float, KeySignatureEvent]] = []
    for signature in parsed.recurse().getElementsByClass(m21key.KeySignature):
        fifths = int(signature.sharps)
        # music21 returns key.Key when MusicXML carries a mode, and the plain
        # KeySignature otherwise. ``asKey()`` guesses C major for an implicit
        # signature, so only a real Key is trusted for the mode.
        if isinstance(signature, m21key.Key):
            mode = signature.mode
            tonic = int(signature.tonic.pitchClass)
        else:
            mode = "major"
            tonic = _tonic_from_fifths(fifths, mode)
        raw.append(
            (
                _event_offset(parsed, signature),
                KeySignatureEvent(beat=0.0, tonic=tonic, mode=mode, fifths=fifths),
            )
        )
    events = _dedupe_events(raw, lambda value: (value.tonic, value.mode, value.fifths))
    if not events:
        warnings.append("no key signature found; assuming C major")
        events = [(0.0, KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0))]
    elif events[0][0] > EPS:
        warnings.append("first key signature does not start at beat 0; assuming C major there")
        events.insert(0, (0.0, KeySignatureEvent(beat=0.0, tonic=0, mode="major", fifths=0)))
    return tuple(
        KeySignatureEvent(beat=beat, tonic=value.tonic, mode=value.mode, fifths=value.fifths)
        for beat, value in events
    )


def _tempo_map(parsed: stream.Score, warnings: list[str]) -> tuple[TempoMark, ...]:
    raw: list[tuple[float, float]] = []
    for mark in parsed.recurse().getElementsByClass(tempo.MetronomeMark):
        bpm = mark.getQuarterBPM()
        if bpm is None:
            continue
        raw.append((_event_offset(parsed, mark), float(bpm)))
    events = _dedupe_events(raw, lambda bpm: round(bpm, 6))
    if not events:
        warnings.append(f"no tempo marking found; assuming {DEFAULT_TEMPO:g} BPM")
        events = [(0.0, DEFAULT_TEMPO)]
    elif events[0][0] > EPS:
        warnings.append(f"first tempo marking does not start at beat 0; assuming {DEFAULT_TEMPO:g} BPM")
        events.insert(0, (0.0, DEFAULT_TEMPO))
    return tuple(TempoMark(beat=beat, bpm=bpm) for beat, bpm in events)


def _dedupe_events(
    raw: Sequence[tuple[float, object]],
    identity: Callable[[object], object],
) -> list[tuple[float, object]]:
    """Sort events by beat and keep changes only (music21 repeats per staff)."""
    ordered = sorted(raw, key=lambda item: item[0])
    result: list[tuple[float, object]] = []
    for beat, value in ordered:
        if result and abs(result[-1][0] - beat) <= EPS:
            continue
        if result and identity(result[-1][1]) == identity(value):
            continue
        result.append((beat, value))
    return result


# ---------------------------------------------------------------- notes
def _notes_and_rests(
    parsed: stream.Score,
    warnings: list[str],
) -> tuple[list[MusicNote], list[Rest]]:
    notes: list[MusicNote] = []
    rests: list[Rest] = []
    for part in parsed.parts:
        base_id, staff = _split_part(part)
        for element in part.recurse().notesAndRests:
            if element.duration.isGrace:
                warnings.append(
                    f"grace note at beat {_event_offset(parsed, element)} was skipped"
                )
                continue
            beat = _event_offset(parsed, element)
            duration = float(element.duration.quarterLength)
            voice_id = _voice_id(element)
            if element.isRest:
                rests.append(
                    Rest(
                        start_beat=beat,
                        duration=duration,
                        part_id=base_id,
                        staff_id=staff,
                        voice_id=voice_id,
                    )
                )
                continue

            if isinstance(element, m21chord.Chord):
                pitches = [int(pitch.midi) for pitch in element.pitches]
                ties = list(element.ties) if element.ties else [None] * len(pitches)
            else:
                pitches = [int(element.pitch.midi)]
                ties = [element.tie]
            for index, pitch in enumerate(pitches):
                tie = ties[index] if index < len(ties) else None
                notes.append(
                    MusicNote(
                        pitch=pitch,
                        start_beat=beat,
                        duration=duration,
                        velocity=80,
                        voice=VOICE_LEFT if staff > 1 else VOICE_RIGHT,
                        part_id=base_id,
                        staff_id=staff,
                        voice_id=voice_id,
                        tie=TieState.parse(tie.type if tie is not None else None),
                    )
                )
    return notes, rests


def _voice_id(element: stream.Music21Object) -> int:
    voice = element.getContextByClass(stream.Voice)
    if voice is None:
        return 1
    text = str(voice.id)
    return int(text) if text.isdigit() else 1


def _tie_warnings(notes: Sequence[MusicNote]) -> list[str]:
    """Flag tie chains that cannot be completed; never drop the notes."""
    warnings: list[str] = []
    for note in notes:
        if note.tie is not TieState.START:
            continue
        expected = (note.part_id, note.staff_id, note.voice_id, note.pitch)
        match = next(
            (
                candidate
                for candidate in notes
                if (candidate.part_id, candidate.staff_id, candidate.voice_id, candidate.pitch)
                == expected
                and abs(candidate.start_beat - note.end_beat) <= EPS
                and candidate.tie in (TieState.CONTINUE, TieState.STOP)
            ),
            None,
        )
        if match is None:
            warnings.append(
                f"tie start on pitch {note.pitch} at beat {note.start_beat} has no matching continuation"
            )
    return warnings


# ---------------------------------------------------------------- misc
def _tonic_from_fifths(fifths: int, mode: str) -> int:
    if mode == "minor":
        return (7 * fifths + 9) % 12
    return (7 * fifths) % 12


def _key_label(event: KeySignatureEvent) -> str:
    return f"{PITCH_CLASS_NAMES[event.tonic]} {event.mode}"


def _title(parsed: stream.Score, source: Path) -> str:
    metadata = parsed.metadata
    if metadata is not None and metadata.title:
        return str(metadata.title)
    return source.stem
