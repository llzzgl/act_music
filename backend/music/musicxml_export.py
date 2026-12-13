"""SongScore -> MusicXML exporter (the inverse of :mod:`musicxml_parser`).

The recognized MusicXML asset is immutable: it keeps everything Audiveris read,
including slurs, lyrics and layout hints that :class:`SongScore` does not model.
After a manual score revision, however, the original asset no longer describes
what the user sees in the correction table.  This module renders the *current*
``SongScore`` back to MusicXML so the workbench can redraw the edited score and
offer it for download.

Design notes
------------
* music21 builds the document: it owns note-type/dot/tuplet spelling,
  ``<backup>`` between voices and the grand-staff ``<staves>`` layout, which is
  exactly the part that is error-prone when written by hand.
* Ties are re-created only where they are structurally required: when a note
  crosses a bar line it is split per measure into a tied chain.  Ties that
  already exist in the ``SongScore`` are preserved (``start`` -> ``stop``,
  ``continue`` -> stop+start).
* Velocity, articulation and layout are *not* exported; MusicXML notation does
  not carry performance dynamics, and the MIDI/WAV rendering is the source of
  truth for those.  This is recorded in the returned warnings.
* Output part ids are rewritten to the ``SongScore`` part ids so repeated
  exports are deterministic (music21 otherwise invents hash ids).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from music21 import chord as m21chord
from music21 import clef, layout, metadata, meter, stream, tempo
from music21 import duration as m21duration
from music21 import expressions as m21expressions
from music21 import key as m21key
from music21 import note as m21note
from music21 import pitch as m21pitch
from music21 import tie as m21tie
from music21.musicxml.m21ToXml import GeneralObjectExporter

from backend.models.song_score import (
    EPS,
    KeySignatureEvent,
    MusicNote,
    Part,
    SongScore,
    TieState,
)

MUSICXML_MEDIA_TYPE = "application/vnd.recordare.musicxml+xml"
_EXPORTER_WARNING = (
    "MusicXML export does not carry velocity, articulation or layout hints; "
    "use the MIDI/WAV rendering for performance details"
)


@dataclass(frozen=True)
class MusicXMLExportResult:
    """Exported document plus the diagnostics the API can surface."""

    xml: str
    warnings: tuple[str, ...] = ()
    part_count: int = 0
    measure_count: int = 0
    note_count: int = 0

    @property
    def size_bytes(self) -> int:
        return len(self.xml.encode("utf-8"))


@dataclass(frozen=True)
class _NoteSegment:
    """One measure-local piece of a (possibly cross-bar) note."""

    start: float
    end: float
    pitch: int
    tie_start: bool
    tie_stop: bool
    fermata: bool = False
    lyric_beat: float | None = None

    @property
    def duration(self) -> float:
        return self.end - self.start


# --------------------------------------------------------------------- public
def export_musicxml(score: SongScore, *, title: str | None = None) -> MusicXMLExportResult:
    """Render ``score`` as a MusicXML 4.0 partwise document.

    Raises ``ValueError`` when the score has no measures (nothing to render).
    """
    if not score.measures:
        raise ValueError("cannot export a MusicXML document without measures")

    warnings: list[str] = []
    notes = list(score.all_notes)
    parts = _resolve_parts(score, notes, warnings)
    document = _build_document(score, parts, notes, title or score.title, warnings)
    xml = _rewrite_part_ids(document, parts)

    return MusicXMLExportResult(
        xml=xml,
        warnings=tuple(dict.fromkeys((*warnings, _EXPORTER_WARNING))),
        part_count=len(parts),
        measure_count=len(score.measures),
        note_count=len(notes),
    )


def write_musicxml(
    score: SongScore,
    path: str | Path,
    *,
    title: str | None = None,
) -> MusicXMLExportResult:
    """Export ``score`` and write the document to ``path`` (UTF-8)."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = export_musicxml(score, title=title)
    destination.write_text(result.xml, encoding="utf-8")
    return result


# ------------------------------------------------------------------ document
def _build_document(
    score: SongScore,
    parts: tuple[Part, ...],
    notes: list[MusicNote],
    title: str,
    warnings: list[str],
) -> stream.Score:
    document = stream.Score()
    meta = metadata.Metadata()
    meta.title = title or "Untitled"
    document.metadata = meta

    for part in parts:
        staff_parts: list[stream.PartStaff] = []
        for staff_id in part.staff_ids:
            staff_part = stream.PartStaff(id=f"{part.part_id}-Staff{staff_id}")
            staff_part.partName = part.name or part.part_id
            _build_staff(staff_part, score, part.part_id, staff_id, notes, warnings)
            staff_parts.append(staff_part)
            document.append(staff_part)
        if len(staff_parts) > 1:
            document.insert(0, layout.StaffGroup(staff_parts, name=part.name, symbol="brace"))
        _insert_events(staff_parts[0], score, warnings)
    return document


def _resolve_parts(
    score: SongScore,
    notes: list[MusicNote],
    warnings: list[str],
) -> tuple[Part, ...]:
    if score.parts:
        return score.parts
    part_ids = sorted({note.part_id for note in notes}) or ["P1"]
    staves = sorted({note.staff_id for note in notes}) or [1]
    warnings.append("the score has no Part records; exporting one derived piano part")
    return tuple(Part(part_id=part_id, name="Piano", staff_ids=tuple(staves)) for part_id in part_ids)


# --------------------------------------------------------------------- staff
def _build_staff(
    staff_part: stream.PartStaff,
    score: SongScore,
    part_id: str,
    staff_id: int,
    notes: list[MusicNote],
    warnings: list[str],
) -> None:
    measures: dict[int, stream.Measure] = {}
    for measure in score.measures:
        # Use the internal (contiguous) number: pickup measures often carry
        # source number 0 and duplicated source numbers would collapse bars.
        rendered = stream.Measure(number=int(measure.measure_number))
        measures[measure.measure_number] = rendered
        staff_part.append(rendered)

    first = measures[score.measures[0].measure_number]
    first.insert(0, clef.TrebleClef() if staff_id == 1 else clef.BassClef())

    lyrics_entries = _extract_lyric_entries(score) if staff_id == 1 else []
    by_measure = _segments_by_measure(score, part_id, staff_id, notes, warnings)
    for measure in score.measures:
        segments = by_measure.get(measure.measure_number, {})
        _fill_measure(
            measures[measure.measure_number],
            measure.duration,
            segments,
            measure.measure_number,
            warnings,
            _spellings_at(score, measure.start_beat),
            lyrics_entries=lyrics_entries,
        )


def _extract_lyric_entries(score: SongScore) -> list[tuple[float, int, str]]:
    """Extract sorted ``(start_beat, line_index, syllable)`` tuples from metadata."""
    raw = score.metadata.get("lyric_alignments")
    if not isinstance(raw, list):
        return []
    entries: list[tuple[float, int, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        syllable = str(item.get("syllable") or "").strip()
        if not syllable:
            continue
        try:
            beat = float(item["start_beat"])
            line_idx = max(0, int(item.get("line", 0)))
        except (KeyError, TypeError, ValueError):
            continue
        entries.append((beat, line_idx, syllable))
    entries.sort(key=lambda entry: (entry[0], entry[1]))
    return entries


def _lyrics_for_beat(
    lyrics_entries: list[tuple[float, int, str]],
    beat: float | None,
) -> list[tuple[int, str]]:
    if beat is None or not lyrics_entries:
        return []
    matched: dict[int, str] = {}
    for entry_beat, line_idx, syllable in lyrics_entries:
        if abs(entry_beat - beat) <= 0.02 and line_idx not in matched:
            matched[line_idx] = syllable
    return sorted(matched.items(), key=lambda item: item[0])


def _segments_by_measure(
    score: SongScore,
    part_id: str,
    staff_id: int,
    notes: list[MusicNote],
    warnings: list[str],
) -> dict[int, dict[int, list[_NoteSegment]]]:
    windows = [(measure.measure_number, measure.start_beat, measure.start_beat + measure.duration) for measure in score.measures]
    result: dict[int, dict[int, list[_NoteSegment]]] = {}
    for note in notes:
        if note.part_id != part_id or note.staff_id != staff_id:
            continue
        pieces = _split_note(note, windows)
        if not pieces:
            warnings.append(
                f"note pitch {note.pitch} at beat {note.start_beat} does not fit any measure; skipped"
            )
            continue
        for measure_number, segment in pieces:
            result.setdefault(measure_number, {}).setdefault(note.voice_id, []).append(segment)
    return result


def _split_note(
    note: MusicNote,
    windows: list[tuple[int, float, float]],
) -> list[tuple[int, _NoteSegment]]:
    start = note.start_beat
    end = note.start_beat + note.duration
    active = [
        (number, bar_start, bar_end)
        for number, bar_start, bar_end in windows
        if bar_end > start + EPS and bar_start < end - EPS
    ]
    if not active:
        return []

    original_start = note.tie in (TieState.START, TieState.CONTINUE)
    original_stop = note.tie in (TieState.STOP, TieState.CONTINUE)
    pieces: list[tuple[int, _NoteSegment]] = []
    last_index = len(active) - 1
    for index, (number, bar_start, bar_end) in enumerate(active):
        segment_start = max(start, bar_start)
        segment_end = min(end, bar_end)
        if segment_end - segment_start <= EPS:
            continue
        # An internal split always needs a tie on both sides; the outer edges
        # keep whatever the score already said.
        tie_start = index < last_index or original_start
        tie_stop = index > 0 or original_stop
        pieces.append(
            (
                number,
                _NoteSegment(
                    start=segment_start - bar_start,
                    end=segment_end - bar_start,
                    pitch=note.pitch,
                    tie_start=tie_start,
                    tie_stop=tie_stop,
                    fermata=note.fermata and index == last_index,
                    lyric_beat=note.start_beat if index == 0 else None,
                ),
            )
        )
    return pieces


# ------------------------------------------------------------------- measure
def _fill_measure(
    measure: stream.Measure,
    bar_duration: float,
    segments_by_voice: dict[int, list[_NoteSegment]],
    measure_number: int,
    warnings: list[str],
    spellings: dict[int, str],
    *,
    lyrics_entries: list[tuple[float, int, str]] = (),
) -> None:
    if not segments_by_voice:
        voice = stream.Voice(id="1")
        _insert_rest(voice, 0.0, bar_duration)
        measure.insert(0, voice)
        return

    next_voice = max(segments_by_voice) + 1
    for voice_pos, voice_id in enumerate(sorted(segments_by_voice)):
        layers = _split_layers(segments_by_voice[voice_id])
        for index, layer in enumerate(layers):
            if index:
                warnings.append(
                    f"measure {measure_number}: voice {voice_id} has overlapping notes; "
                    f"wrote them as voice {next_voice}"
                )
            rendered = stream.Voice(id=str(voice_id if index == 0 else next_voice))
            if index:
                next_voice += 1
            _fill_voice(
                rendered,
                layer,
                bar_duration,
                spellings,
                lyrics_entries=lyrics_entries if (voice_pos == 0 and index == 0) else (),
            )
            measure.insert(0, rendered)


def _split_layers(segments: list[_NoteSegment]) -> list[list[_NoteSegment]]:
    """Greedy layer assignment so overlapping notes never share a voice."""
    layers: list[list[_NoteSegment]] = []
    for segment in sorted(segments, key=lambda item: (item.start, item.pitch)):
        for layer in layers:
            if all(
                segment.end <= other.start + EPS or segment.start >= other.end - EPS
                for other in layer
            ):
                layer.append(segment)
                break
        else:
            layers.append([segment])
    return layers


def _fill_voice(
    voice: stream.Voice,
    segments: list[_NoteSegment],
    bar_duration: float,
    spellings: dict[int, str],
    *,
    lyrics_entries: list[tuple[float, int, str]] = (),
) -> None:
    grouped: dict[tuple[float, float], list[_NoteSegment]] = {}
    for segment in segments:
        grouped.setdefault((round(segment.start, 6), round(segment.end, 6)), []).append(segment)

    cursor = 0.0
    for (start, end), members in sorted(grouped.items()):
        if start > cursor + EPS:
            _insert_rest(voice, cursor, start - cursor)
        _insert_chord(voice, start, end, members, spellings, lyrics_entries=lyrics_entries)
        cursor = max(cursor, end)
    if cursor < bar_duration - EPS:
        _insert_rest(voice, cursor, bar_duration - cursor)


def _insert_chord(
    voice: stream.Voice,
    start: float,
    end: float,
    members: list[_NoteSegment],
    spellings: dict[int, str],
    *,
    lyrics_entries: list[tuple[float, int, str]] = (),
) -> None:
    parts = _duration_parts(end - start)
    offset = start
    lyric_beat = next((m.lyric_beat for m in members if m.lyric_beat is not None), None)
    matched_lyrics = _lyrics_for_beat(list(lyrics_entries), lyric_beat)
    for index, length in enumerate(parts):
        first = index == 0
        last = index == len(parts) - 1
        pitches = [_pitch_object(member.pitch, spellings) for member in members]
        if len(pitches) == 1:
            rendered: stream.Music21Object = m21note.Note(pitches[0])
        else:
            rendered = m21chord.Chord(pitches)
        _set_duration(rendered, length)
        if len(pitches) == 1:
            member = members[0]
            _apply_tie(
                rendered,
                member.tie_start if last else True,
                member.tie_stop if first else True,
            )
            if first and matched_lyrics:
                for line_idx, syllable in matched_lyrics:
                    rendered.lyrics.append(m21note.Lyric(text=syllable, number=line_idx + 1))
            if last and member.fermata:
                rendered.expressions.append(m21expressions.Fermata())
        else:
            for member, chord_note in zip(members, rendered.notes, strict=True):
                _apply_tie(
                    chord_note,
                    member.tie_start if last else True,
                    member.tie_stop if first else True,
                )
            if first and matched_lyrics:
                for line_idx, syllable in matched_lyrics:
                    rendered.notes[0].lyrics.append(m21note.Lyric(text=syllable, number=line_idx + 1))
            if last and any(m.fermata for m in members):
                rendered.expressions.append(m21expressions.Fermata())
        voice.insert(offset, rendered)
        offset += length


def _spellings_at(score: SongScore, beat: float) -> dict[int, str]:
    """Map pitch class -> spelled name for the key active at ``beat``.

    ``SongScore`` stores MIDI numbers only, so the original spelling is gone.
    Using the key scale keeps flat keys flat (E-flat instead of D-sharp) while
    leaving chromatic notes on the default sharp spelling.
    """
    event = None
    for candidate in score.key_signature_events:
        if candidate.beat <= beat + EPS:
            event = candidate
    if event is None:
        return {}
    mode = "minor" if event.mode == "minor" else "major"
    try:
        scale = m21key.KeySignature(int(event.fifths)).asKey(mode).getScale()
    except (ValueError, m21key.KeyException):  # pragma: no cover - defensive
        return {}
    return {pitch.pitchClass: pitch.name for pitch in scale.pitches}


def _pitch_object(midi_pitch: int, spellings: dict[int, str]) -> m21pitch.Pitch:
    name = spellings.get(midi_pitch % 12)
    octave = midi_pitch // 12 - 1
    if name:
        try:
            spelled = m21pitch.Pitch(f"{name}{octave}")
        except (ValueError, m21pitch.PitchException):  # pragma: no cover - defensive
            return m21pitch.Pitch(midi_pitch)
        # B#/Cb style spellings cross an octave boundary; keep the MIDI value.
        while spelled.midi < midi_pitch:
            spelled.octave += 1
        while spelled.midi > midi_pitch:
            spelled.octave -= 1
        return spelled
    return m21pitch.Pitch(midi_pitch)


def _insert_rest(voice: stream.Voice, start: float, length: float) -> None:
    if length <= EPS:
        return
    offset = start
    for part in _duration_parts(length):
        rest = m21note.Rest()
        _set_duration(rest, part)
        voice.insert(offset, rest)
        offset += part


def _duration_parts(quarter_length: float) -> list[float]:
    """Split durations music21 calls "complex" (e.g. 2.5) into simple parts.

    With ``makeNotation=False`` music21 refuses durations whose single symbol
    does not exist; splitting them into components keeps the export valid and
    the ties/rests continuous.  Unrepresentable OMR-normalized floats (such as
    ``3 / 4.25``) are quantized to the nearest 1/8 beat (32nd note) so export
    never fails with a 500 error.
    """
    if quarter_length <= EPS:
        return []
    try:
        parsed = m21duration.Duration(quarter_length)
        if parsed.type == "inexpressible" or any(
            c.type == "inexpressible" for c in parsed.components
        ):
            raise m21duration.DurationException("inexpressible duration")
    except m21duration.DurationException:
        quantized = max(0.125, round(quarter_length * 8.0) / 8.0)
        parsed = m21duration.Duration(quantized)
        if parsed.type == "complex":
            return [float(component.quarterLength) for component in parsed.components]
        return [quantized]
    if parsed.type == "complex":
        return [float(component.quarterLength) for component in parsed.components]
    return [quarter_length]


def _set_duration(element: stream.Music21Object, quarter_length: float) -> None:
    try:
        dur = m21duration.Duration(quarter_length)
        if dur.type == "inexpressible":
            raise m21duration.DurationException("inexpressible duration")
        element.duration = dur
    except m21duration.DurationException:
        element.duration = m21duration.Duration(max(0.125, round(quarter_length * 8.0) / 8.0))


def _apply_tie(element: stream.Music21Object, tie_start: bool, tie_stop: bool) -> None:
    if tie_start and tie_stop:
        element.tie = m21tie.Tie("continue")
    elif tie_start:
        element.tie = m21tie.Tie("start")
    elif tie_stop:
        element.tie = m21tie.Tie("stop")
    else:
        element.tie = None


# -------------------------------------------------------------------- events
def _insert_events(staff_part: stream.PartStaff, score: SongScore, warnings: list[str]) -> None:
    measures = [measure for measure in staff_part.getElementsByClass(stream.Measure)]
    if not measures:
        return
    windows = [(measure.measure_number, measure.start_beat, measure.start_beat + measure.duration) for measure in score.measures]

    for event in score.key_signature_events:
        target = _target_measure(measures, windows, event.beat, warnings)
        if target is None:
            warnings.append(f"key signature change at beat {event.beat} is outside the score; skipped")
            continue
        measure, offset = target
        measure.insert(offset, _key_object(event))

    for event in score.time_signature_events:
        target = _target_measure(measures, windows, event.beat, warnings)
        if target is None:
            warnings.append(f"time signature change at beat {event.beat} is outside the score; skipped")
            continue
        measure, offset = target
        signature = event.time_signature
        measure.insert(offset, meter.TimeSignature(f"{signature.numerator}/{signature.denominator}"))

    for mark in score.tempo_map:
        # A tempo direction may sit mid-measure, so it is placed exactly.
        target = _target_measure(measures, windows, mark.beat, warnings=[], allow_mid_measure=True)
        if target is None:
            warnings.append(f"tempo change at beat {mark.beat} is outside the score; skipped")
            continue
        measure, offset = target
        measure.insert(offset, tempo.MetronomeMark(number=mark.bpm))


def _target_measure(
    measures: list[stream.Measure],
    windows: list[tuple[int, float, float]],
    beat: float,
    warnings: list[str],
    *,
    allow_mid_measure: bool = False,
) -> tuple[stream.Measure, float] | None:
    for index, (measure, (_, start, end)) in enumerate(zip(measures, windows, strict=True)):
        if not start - EPS <= beat < end - EPS:
            continue
        offset = beat - start
        if offset <= EPS or allow_mid_measure:
            return measure, offset
        # MusicXML attributes are only reliably written at bar boundaries;
        # music21 silently drops a mid-measure <key>/<time> element.
        if index + 1 < len(measures):
            warnings.append(
                f"key/time change at beat {beat} is inside bar {index + 1}; "
                f"moved to the next bar line"
            )
            return measures[index + 1], 0.0
        return None
    return None


def _key_object(event: KeySignatureEvent) -> stream.Music21Object:
    """Prefer the fifths-based spelling so flat keys come out flat."""
    mode = "minor" if event.mode == "minor" else "major"
    try:
        return m21key.KeySignature(int(event.fifths)).asKey(mode)
    except (ValueError, m21key.KeyException):  # pragma: no cover - defensive
        return m21key.Key(PITCH_NAMES[event.tonic % 12], mode)


PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


# ------------------------------------------------------------------ ids/post
def _rewrite_part_ids(document: stream.Score, parts: tuple[Part, ...]) -> str:
    exporter = GeneralObjectExporter(document)
    # Our measures are already complete (rests are written explicitly), and
    # music21 would otherwise pad a pickup bar to the full time signature.
    exporter.makeNotation = False
    xml = exporter.parse().decode("utf-8")
    root = ET.fromstring(xml)
    identification = root.find("identification")
    if identification is not None:
        for creator in identification.findall("creator"):
            if creator.get("type") == "composer" and (creator.text or "").strip() == "Music21":
                identification.remove(creator)
    listed = root.findall("./part-list/score-part")
    rendered = root.findall("./part")
    used: set[str] = set()
    for index, (listed_part, rendered_part) in enumerate(zip(listed, rendered, strict=False)):
        source = parts[index].part_id if index < len(parts) else f"P{index + 1}"
        new_id = _unique_id(source, used, index)
        listed_part.set("id", new_id)
        rendered_part.set("id", new_id)
        name = listed_part.find("part-name")
        if name is not None and index < len(parts):
            name.text = parts[index].name or new_id
    body = ET.tostring(root, encoding="unicode")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">\n' + body
    )


def _unique_id(source: str, used: set[str], index: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "", source or "") or f"P{index + 1}"
    if not cleaned[0].isalpha():
        cleaned = f"P{cleaned}"
    candidate = cleaned
    suffix = 2
    while candidate in used:
        candidate = f"{cleaned}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


__all__ = [
    "MUSICXML_MEDIA_TYPE",
    "MusicXMLExportResult",
    "export_musicxml",
    "write_musicxml",
]
