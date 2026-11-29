"""Phase A arrangement analysis: phrases, harmony labels and density hints.

This module deliberately does not generate notes.  It reads a parsed
:class:`SongScore` (with chords already inferred, printed or manually edited)
and produces an inspectable :class:`ArrangementPlan`:

* phrase boundaries (fixed by ``phrase_bars`` for now),
* Roman numerals, harmonic functions and cadences,
* a simple tension estimate,
* melody range/density,
* suggested horizontal/vertical density and a texture preset.

The labels are explanatory heuristics.  They are meant to be reviewed and
later edited, not treated as a unique music-theory ground truth.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import pi, sin

from backend.models.arrangement_plan import (
    AnalyzedChord,
    ArrangementPlan,
    PhrasePlan,
)
from backend.models.chord_event import ChordAnalysis
from backend.models.song_score import EPS, Chord, MusicNote, Section, SongScore
from backend.music.chord_analysis import analyze_chords
from backend.music.theory import (
    CHORD_INTERVALS,
    PITCH_CLASS_NAMES,
    normalize_mode,
    parse_key_name,
    scale_pitch_classes,
)

_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII")
_QUALITY_TENSION: dict[str, float] = {
    "maj": 0.05,
    "min": 0.10,
    "dim": 0.38,
    "aug": 0.50,
    "dom7": 0.28,
    "maj7": 0.22,
    "min7": 0.22,
    "m7b5": 0.42,
    "sus2": 0.18,
    "sus4": 0.18,
}
_FIGURES: dict[int, tuple[str, ...]] = {
    3: ("", "6", "64"),
    4: ("7", "65", "43", "42"),
}


def build_arrangement_plan(
    score: SongScore,
    *,
    analysis: ChordAnalysis | None = None,
    phrase_bars: int = 4,
) -> ArrangementPlan:
    """Analyse ``score`` into phrases and arrangement hints.

    ``analysis`` may be supplied when the caller already has an edited chord
    analysis.  Otherwise the score's ``chords`` are used, falling back to
    :func:`analyze_chords` when the score has no chord windows.
    """
    if not score.measures:
        raise ValueError("cannot plan an empty score")
    if phrase_bars < 1:
        raise ValueError(f"phrase_bars must be >= 1, got {phrase_bars}")

    tonic_pc, key_mode = parse_key_name(score.tonal_center or score.key)
    mode = normalize_mode(key_mode)
    scale = scale_pitch_classes(tonic_pc, mode)

    chords = _plan_chords(score, analysis)
    warnings: list[str] = []
    if not chords:
        warnings.append("no chord windows were available; harmony labels are empty")

    total_bars = score.total_bars
    phrases: list[PhrasePlan] = []
    for index, start_bar in enumerate(range(1, total_bars + 1, phrase_bars), 1):
        end_bar = min(start_bar + phrase_bars - 1, total_bars)
        start_beat = score.measures[start_bar - 1].start_beat
        end_beat = score.measures[end_bar - 1].end_beat
        phrase_chords = [
            chord for chord in chords if _overlaps(chord.start_beat, chord.end_beat, start_beat, end_beat)
        ]
        analysed = tuple(
            _analyze_chord(chord, tonic_pc, scale, bar_beats=score.bar_beats)
            for chord in phrase_chords
        )
        melody = _melody_notes(score, start_beat, end_beat)
        pickup_beats, start_offset_beats = analyze_bar_pickup(score, start_bar)
        phrase = _build_phrase(
            index=index,
            start_bar=start_bar,
            end_bar=end_bar,
            start_beat=start_beat,
            end_beat=end_beat,
            section=_section_name(score.sections, start_bar, end_bar),
            chords=analysed,
            melody=melody,
            total_phrases=max(1, (total_bars + phrase_bars - 1) // phrase_bars),
            bar_beats=score.bar_beats,
            tonic_pc=tonic_pc,
            pickup_beats=pickup_beats,
            start_offset_beats=start_offset_beats,
        )
        phrases.append(phrase)
        if phrase.cadence == "none":
            warnings.append(
                f"bars {start_bar}-{end_bar}: no cadence detected at the phrase end"
            )
        if end_bar == total_bars and phrase.bar_count < phrase_bars:
            warnings.append(
                f"bars {start_bar}-{end_bar}: final phrase is shorter than "
                f"{phrase_bars} bars"
            )

    return ArrangementPlan(
        song_id=score.song_id,
        title=score.title,
        key=score.tonal_center or score.key,
        mode=mode,
        tempo=score.tempo,
        time_signature=str(score.time_signature),
        bar_beats=score.bar_beats,
        total_bars=total_bars,
        phrase_bars=phrase_bars,
        phrases=tuple(phrases),
        warnings=tuple(dict.fromkeys(warnings)),
    )


# --------------------------------------------------------------------- chords
def _plan_chords(score: SongScore, analysis: ChordAnalysis | None) -> Sequence[Chord]:
    if analysis is not None and analysis.events:
        return analysis.to_chords()
    if score.chords:
        return score.chords
    return analyze_chords(score).to_chords()


def _overlaps(start: float, end: float, window_start: float, window_end: float) -> bool:
    return start < window_end - EPS and end > window_start + EPS


def _analyze_chord(
    chord: Chord,
    tonic_pc: int,
    scale: tuple[int, ...],
    *,
    bar_beats: float,
) -> AnalyzedChord:
    degree, accidental = _degree_for_root(chord.root_pc, scale)
    inversion, is_chord_bass = _inversion(chord)
    roman = _roman_numeral(chord, degree, accidental, inversion, is_chord_bass)
    tension = _chord_tension(
        chord,
        bar_beats=bar_beats,
        is_diatonic_root=accidental == "",
        inversion=inversion,
        is_chord_bass=is_chord_bass,
    )
    return AnalyzedChord(
        symbol=chord.symbol,
        roman=roman,
        function=_function(degree),
        root_pc=chord.root_pc,
        quality=chord.quality,
        bass_pc=chord.bass_pc,
        inversion=inversion,
        degree=degree,
        start_beat=chord.start_beat,
        duration=chord.duration,
        tension=tension,
    )


def _degree_for_root(root_pc: int, scale: tuple[int, ...]) -> tuple[int, str]:
    """Return ``(1-based degree, accidental prefix)`` for a pitch class.

    The closest scale degree wins; a tie prefers the flatter spelling, which
    keeps common borrowed chords readable (``Bb`` in A major -> ``bII`` rather
    than ``#I``).  The result is a display label, not a claim that the chord is
    diatonic.
    """
    best: tuple[int, int, int, int] | None = None
    for index, scale_pc in enumerate(scale):
        diff = (root_pc - scale_pc) % 12
        signed = diff if diff <= 6 else diff - 12
        key = (abs(signed), 0 if signed < 0 else 1, index)
        if best is None or key < best[:3]:
            best = (key[0], key[1], key[2], signed)
    assert best is not None
    _, _, index, signed = best
    if signed == 0:
        accidental = ""
    elif signed == 1:
        accidental = "#"
    elif signed == -1:
        accidental = "b"
    elif signed == 2:
        accidental = "##"
    elif signed == -2:
        accidental = "bb"
    else:  # pragma: no cover - every pitch class is within 2 semitones of a scale tone
        accidental = "?"
    return index + 1, accidental


def _inversion(chord: Chord) -> tuple[int, bool]:
    """Return ``(inversion, bass_is_chord_tone)`` for a chord window."""
    if chord.bass_pc is None:
        return 0, True
    relative = (chord.bass_pc - chord.root_pc) % 12
    intervals = CHORD_INTERVALS[chord.quality]
    if relative in intervals:
        return intervals.index(relative), True
    return 0, False


def _roman_numeral(
    chord: Chord,
    degree: int,
    accidental: str,
    inversion: int,
    is_chord_bass: bool,
) -> str:
    base = _ROMAN[degree - 1]
    upper = chord.quality in ("maj", "aug", "dom7", "maj7", "sus2", "sus4")
    if not upper:
        base = base.lower()
    suffix = {
        "maj": "",
        "min": "",
        "dim": "°",
        "aug": "+",
        "dom7": "7",
        "maj7": "maj7",
        "min7": "7",
        "m7b5": "ø7",
        "sus2": "sus2",
        "sus4": "sus4",
    }[chord.quality]
    slash = ""
    if inversion:
        figures = _FIGURES.get(len(CHORD_INTERVALS[chord.quality]), ())
        figure = figures[inversion] if inversion < len(figures) else ""
        # A seventh chord's inversion figure replaces the root-position 7:
        # V7 -> V65, ii7 -> ii65, iiø7 -> iiø65.
        if chord.quality in ("dom7", "min7", "maj7", "m7b5"):
            seventh_prefix = {"maj7": "maj", "m7b5": "ø"}.get(chord.quality, "")
            suffix = f"{seventh_prefix}{figure}"
        else:
            suffix = f"{suffix}{figure}"
    slash = ""
    if chord.bass_pc is not None and not is_chord_bass:
        slash = f"/{PITCH_CLASS_NAMES[chord.bass_pc]}"
    return f"{accidental}{base}{suffix}{slash}"


def _function(degree: int) -> str:
    if degree in (1, 3, 6):
        return "T"
    if degree in (2, 4):
        return "S"
    if degree in (5, 7):
        return "D"
    return "?"


def _chord_tension(
    chord: Chord,
    *,
    bar_beats: float,
    is_diatonic_root: bool,
    inversion: int,
    is_chord_bass: bool,
) -> float:
    tension = _QUALITY_TENSION.get(chord.quality, 0.2)
    if not is_diatonic_root:
        tension += 0.22
    if inversion:
        tension += 0.05 * inversion
    if not is_chord_bass:
        tension += 0.10
    if chord.duration < bar_beats / 2 - EPS:
        tension += 0.05
    return _clamp01(tension)


# -------------------------------------------------------------------- melody
def _melody_notes(score: SongScore, start_beat: float, end_beat: float) -> list[MusicNote]:
    return [
        note
        for note in score.all_notes
        if _overlaps(note.start_beat, note.end_beat, start_beat, end_beat)
    ]


def _note_name(pitch: int) -> str:
    return f"{PITCH_CLASS_NAMES[pitch % 12]}{pitch // 12 - 1}"


def _melody_final_pc(notes: Sequence[MusicNote]) -> int | None:
    if not notes:
        return None
    last = max(notes, key=lambda note: (note.start_beat, note.end_beat, note.pitch))
    return last.pitch % 12


def _non_chord_ratio(notes: Sequence[MusicNote], chords: Sequence[AnalyzedChord]) -> float:
    if not notes or not chords:
        return 0.0
    hits = 0
    for note in notes:
        active = next(
            (
                chord
                for chord in chords
                if chord.start_beat - EPS <= note.start_beat < chord.end_beat - EPS
            ),
            None,
        )
        if active is None:
            continue
        pcs = {
            (active.root_pc + interval) % 12
            for interval in CHORD_INTERVALS[active.quality]
        }
        if note.pitch % 12 not in pcs:
            hits += 1
    return hits / len(notes)


def analyze_bar_pickup(score: SongScore, start_bar: int) -> tuple[float, float]:
    """Analyze pickup/anacrusis beats for a phrase or segment starting at ``start_bar``."""
    if not score.measures:
        return 0.0, 0.0
    bar_idx = min(max(1, int(start_bar)), len(score.measures))
    measure = score.measures[bar_idx - 1]
    bar_start = float(measure.start_beat)
    bar_dur = float(measure.duration)
    bar_end = float(measure.end_beat)

    melody = [
        note
        for note in score.all_notes
        if note.start_beat >= bar_start - EPS and note.start_beat < bar_end - EPS and note.voice == 0
    ]
    if not melody:
        melody = [
            note
            for note in score.all_notes
            if note.start_beat >= bar_start - EPS and note.start_beat < bar_end - EPS
        ]

    start_offset = 0.0
    if melody:
        first_beat = min(note.start_beat for note in melody)
        offset = max(0.0, first_beat - bar_start)
        if offset > EPS and offset < bar_dur - EPS:
            start_offset = round(offset, 4)

    is_incomplete_bar = getattr(measure, "is_pickup", False) or bar_dur < score.bar_beats - EPS
    if is_incomplete_bar:
        pickup_beats = round(max(0.0, bar_dur - start_offset), 4)
    elif start_offset > EPS:
        pickup_beats = round(max(0.0, bar_dur - start_offset), 4)
    else:
        pickup_beats = 0.0
    return pickup_beats, start_offset


# -------------------------------------------------------------------- phrase
def _build_phrase(
    *,
    index: int,
    start_bar: int,
    end_bar: int,
    start_beat: float,
    end_beat: float,
    section: str,
    chords: tuple[AnalyzedChord, ...],
    melody: Sequence[MusicNote],
    total_phrases: int,
    bar_beats: float,
    tonic_pc: int,
    pickup_beats: float = 0.0,
    start_offset_beats: float = 0.0,
) -> PhrasePlan:
    cadence = _cadence(chords, melody, tonic_pc)
    tension = _phrase_tension(chords, melody, end_beat - start_beat)
    peak = max((note.pitch for note in melody), default=0)
    density = len(melody) / max(EPS, end_beat - start_beat)
    hd, vd, texture = _suggest_density(
        index=index,
        total_phrases=total_phrases,
        tension=tension,
        melody_density=density,
        is_last=index == total_phrases,
    )
    notes: list[str] = []
    if not chords:
        notes.append("no chord window covers this phrase")
    if not melody:
        notes.append("no melody notes in this phrase")
    if cadence == "none" and chords:
        notes.append(
            f"phrase ends on {chords[-1].roman or chords[-1].symbol}; "
            "no PAC/IAC/HC detected"
        )
    return PhrasePlan(
        index=index,
        section=section,
        start_bar=start_bar,
        end_bar=end_bar,
        start_beat=start_beat,
        end_beat=end_beat,
        chords=chords,
        cadence=cadence,
        cadence_bar=end_bar if cadence != "none" else None,
        tension=round(tension, 3),
        melody_peak=peak,
        melody_peak_name=_note_name(peak) if peak else "",
        melody_final=_note_name(melody[-1].pitch) if melody else "",
        melody_density=round(density, 3),
        suggested_hd=round(hd, 2),
        suggested_vd=vd,
        suggested_texture=texture,
        notes=tuple(notes),
        pickup_beats=round(pickup_beats, 4),
        start_offset_beats=round(start_offset_beats, 4),
    )


def _cadence(
    chords: Sequence[AnalyzedChord],
    melody: Sequence[MusicNote],
    tonic_pc: int,
) -> str:
    if not chords:
        return "none"
    last = chords[-1]
    previous = chords[-2] if len(chords) > 1 else None
    final_pc = _melody_final_pc(melody)
    last_is_tonic = last.degree == 1
    last_is_dominant = last.degree == 5
    previous_is_dominant = previous is not None and previous.degree == 5
    previous_is_subdominant = previous is not None and previous.degree == 4

    if last_is_tonic:
        root_bass = last.bass_pc is None or last.bass_pc == last.root_pc
        if previous_is_dominant and final_pc == tonic_pc and root_bass:
            return "PAC"
        if previous_is_dominant:
            return "IAC"
        if previous_is_subdominant:
            return "plagal"
        return "tonic"
    if last_is_dominant:
        return "HC"
    if previous_is_dominant and last.degree == 6:
        return "deceptive"
    return "none"


def _phrase_tension(
    chords: Sequence[AnalyzedChord],
    melody: Sequence[MusicNote],
    duration_beats: float,
) -> float:
    if not chords:
        return 0.0
    mean_chord = sum(chord.tension for chord in chords) / len(chords)
    non_chord = _non_chord_ratio(melody, chords)
    peak = max((note.pitch for note in melody), default=60)
    register = _clamp01((peak - 60) / 36.0)
    harmonic_rhythm = len(chords) / max(1.0, duration_beats / 4.0)
    density = min(0.1, max(0.0, harmonic_rhythm - 1.0) * 0.05)
    return _clamp01(0.65 * mean_chord + 0.2 * non_chord + 0.1 * register + density)


def _suggest_density(
    *,
    index: int,
    total_phrases: int,
    tension: float,
    melody_density: float,
    is_last: bool,
) -> tuple[float, int, str]:
    # A mild arch: later phrases are fuller, then the final phrase relaxes.
    arc = sin(pi * (index - 0.5) / max(1, total_phrases))
    if is_last:
        arc *= 0.7
    hd = 0.9 + 1.0 * arc + 0.4 * tension - 0.12 * max(0.0, melody_density - 2.0)
    hd = max(0.5, min(3.0, hd))
    # Vertical density follows the same arch, with tension able to push a
    # phrase to four voices even when the horizontal density is moderate.
    vd = 2
    if hd >= 1.5:
        vd = 3
    if hd >= 2.2 or tension >= 0.55:
        vd = 4
    vd = max(1, min(4, vd))
    if is_last and tension < 0.3:
        texture = "outro_sustain"
    elif hd < 1.2:
        texture = "hymn"
    elif hd < 2.0:
        texture = "ballad_arpeggio"
    else:
        texture = "pop_wide"
    return hd, vd, texture


# -------------------------------------------------------------------- helpers
def _section_name(sections: Sequence[Section], start_bar: int, end_bar: int) -> str:
    names = [
        section.name
        for section in sections
        if section.start_bar <= end_bar and section.end_bar >= start_bar
    ]
    return "+".join(dict.fromkeys(names)) or "body"


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))
