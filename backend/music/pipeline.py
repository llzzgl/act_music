"""End-to-end PoC pipeline: config -> SongScore -> MIDI -> WAV.

One call to :func:`generate` performs every step required by phase 1, which is
what the CLI exposes as a single command.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path
from typing import Any

from backend.audio.audio_renderer import (
    DEFAULT_GAIN,
    DEFAULT_SAMPLE_RATE,
    RenderResult,
    render_midi_to_wav,
    verify_expected_duration,
)
from backend.models.arrangement_plan import ArrangementPlan
from backend.models.chord_event import ChordAnalysis, ChordEvent, ChordSource
from backend.models.song_score import (
    EPS,
    ArrangementConfig,
    Chord,
    Hand,
    KeySignatureEvent,
    Measure,
    MusicNote,
    ScoreBuildResult,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
    Track,
    notes_by_measure,
    parse_progression,
    with_measure_notes,
)
from backend.music.chord_analysis import (
    analysis_mode,
    analyze_chords,
)
from backend.music.emotion import EMOTION_KEYS, get_emotion, resolve_tempo, tempo_source
from backend.music.expression import build_expression_plan
from backend.music.global_plan import (
    GlobalArrangementPlan,
    apply_global_dynamics,
    build_global_plan,
)
from backend.music.midi_generator import write_midi
from backend.music.motif import has_explicit_intro, select_closing_intro_window
from backend.music.phrase_analysis import build_arrangement_plan
from backend.music.piano_arranger import arrange_progression, split_by_hand
from backend.music.section_generator import build_intro, build_outro
from backend.music.texture_arranger import (
    TEXTURE_PATTERN,
    _pedal_events,
    arrange_texture,
)
from backend.music.theory import (
    chord_symbol,
    key_fifths,
    key_pitch_class,
    parse_chord,
    parse_key_name,
)
from backend.music.timeline import BarPosition, ScoreTimeline

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MIDI_DIR = PROJECT_ROOT / "storage" / "midi"
DEFAULT_AUDIO_DIR = PROJECT_ROOT / "storage" / "audio"

DEFAULT_PROGRESSION: tuple[str, ...] = ("C", "G", "Am", "F")

_INTRO_VELOCITY_SCALE = 0.7
_BODY_VELOCITY_SCALE = 1.0
_OUTRO_VELOCITY_SCALE = 0.85


@dataclass(frozen=True)
class PocConfig:
    """User-facing parameters for one generated accompaniment."""

    pattern: str = "arpeggio"
    key: str = "C"
    tempo: float = 80.0
    time_signature: TimeSignature = field(default_factory=lambda: TimeSignature(4, 4))
    progression: tuple[str, ...] = DEFAULT_PROGRESSION
    intro_bars: int = 4
    body_bars: int = 8
    outro_bars: int = 4
    right_hand_octave: int = 4
    left_hand_octave: int = 3
    final_bass_octave: int = 2
    velocity: int = 80
    program: int = 0
    gain: float = DEFAULT_GAIN
    sample_rate: int = DEFAULT_SAMPLE_RATE
    normalize: bool = True
    trim_tail: bool = False
    soundfont: str | None = None

    def __post_init__(self) -> None:
        if self.tempo <= 0:
            raise ValueError(f"tempo must be > 0, got {self.tempo}")
        if self.intro_bars + self.body_bars + self.outro_bars == 0:
            raise ValueError("the song must contain at least one bar")
        if self.body_bars > 0 and not self.progression:
            raise ValueError("a non-empty progression is required for the body")
        if self.pattern == "texture":
            raise ValueError(
                "the texture pattern needs a source score; use --jianpu, "
                "--musicxml or --image"
            )
        # Validate the arrangement early so the CLI fails with a clear message.
        self.arrangement()

    def arrangement(self) -> ArrangementConfig:
        return ArrangementConfig(
            pattern=self.pattern,
            intro_bars=self.intro_bars,
            body_bars=self.body_bars,
            outro_bars=self.outro_bars,
            right_hand_octave=self.right_hand_octave,
            left_hand_octave=self.left_hand_octave,
            final_bass_octave=self.final_bass_octave,
            velocity=self.velocity,
            program=self.program,
        )

    @property
    def song_id(self) -> str:
        key = self.key.replace("#", "sharp").replace("b", "flat").replace(" ", "")
        return f"poc-{self.pattern}-{key}-{int(self.tempo)}bpm"


@dataclass(frozen=True)
class _Segment:
    name: str
    chords: list[Chord]
    velocity_scale: float
    final: bool


def _body_chords(config: PocConfig, start_beat: float) -> list[Chord]:
    """Repeat the progression once per body bar, resolving each symbol."""
    bar_beats = config.time_signature.bar_beats
    progression = parse_progression(config.progression)
    chords: list[Chord] = []
    for index in range(config.body_bars):
        spec = parse_chord(progression[index % len(progression)])
        chords.append(
            Chord(
                symbol=spec.symbol,
                root_pc=spec.root_pc,
                quality=spec.quality,
                start_beat=start_beat + index * bar_beats,
                duration=bar_beats,
            )
        )
    return chords


def _segments(config: PocConfig) -> list[_Segment]:
    key_pc = key_pitch_class(config.key)
    bar_beats = config.time_signature.bar_beats
    intro_start = 0.0
    body_start = config.intro_bars * bar_beats
    outro_start = (config.intro_bars + config.body_bars) * bar_beats

    segments = [
        _Segment(
            "intro",
            build_intro(
                key_pc,
                bars=config.intro_bars,
                bar_beats=bar_beats,
                start_beat=intro_start,
            ),
            _INTRO_VELOCITY_SCALE,
            final=False,
        ),
        _Segment(
            "body",
            _body_chords(config, body_start),
            _BODY_VELOCITY_SCALE,
            # Without an outro the body itself must supply the sustained ending.
            final=config.outro_bars == 0,
        ),
        _Segment(
            "outro",
            build_outro(
                key_pc,
                bars=config.outro_bars,
                bar_beats=bar_beats,
                start_beat=outro_start,
            ),
            _OUTRO_VELOCITY_SCALE,
            final=True,
        ),
    ]
    return [segment for segment in segments if segment.chords]


def _sections(config: PocConfig, segments: list[_Segment]) -> tuple[Section, ...]:
    sections: list[Section] = []
    cursor = 1
    for segment in segments:
        end = cursor + len(segment.chords) - 1
        sections.append(Section(name=segment.name, start_bar=cursor, end_bar=end))
        cursor = end + 1
    return tuple(sections)


def build_score(config: PocConfig) -> SongScore:
    """Assemble the complete arrangement (intro + body + outro) as a SongScore."""
    arrangement = config.arrangement()
    bar_beats = config.time_signature.bar_beats
    segments = _segments(config)

    chords: list[Chord] = []
    notes: list[MusicNote] = []
    is_compound_68 = (
        config.time_signature.numerator == 6
        and config.time_signature.denominator == 8
    )
    is_triple_34 = (
        config.time_signature.numerator == 3
        and config.time_signature.denominator == 4
    )
    for segment in segments:
        chords.extend(segment.chords)
        notes.extend(
            arrange_progression(
                segment.chords,
                arrangement,
                velocity_scale=segment.velocity_scale,
                final_chord=segment.final,
                is_compound_68=is_compound_68,
                is_triple_34=is_triple_34,
            )
        )

    total_bars = len(chords)
    if total_bars == 0:  # pragma: no cover - guarded by PocConfig
        raise ValueError("the arrangement produced no bars")
    measures = notes_by_measure(notes, bar_beats, total_bars)
    by_hand = split_by_hand(notes)

    tracks = (
        _track(0, Hand.RIGHT, arrangement.program, by_hand[Hand.RIGHT]),
        _track(1, Hand.LEFT, arrangement.program, by_hand[Hand.LEFT]),
    )

    segment_chords = {segment.name: [chord.symbol for chord in segment.chords] for segment in segments}
    tonic = key_pitch_class(config.key)
    fifths = ((tonic * 7 + 5) % 12) - 5
    score = SongScore(
        song_id=config.song_id,
        title=f"Phase 1 PoC - {config.key} major - {config.pattern}",
        key=f"{config.key} major",
        tempo=float(config.tempo),
        time_signature=config.time_signature,
        tempo_map=(TempoMark(beat=0.0, bpm=float(config.tempo)),),
        measures=measures,
        sections=_sections(config, segments),
        chords=tuple(chords),
        tracks=tracks,
        arrangement=arrangement,
        notes=tuple(notes),
        key_signature_events=(
            KeySignatureEvent(beat=0.0, tonic=tonic, mode="major", fifths=fifths),
        ),
        time_signature_events=(
            TimeSignatureEvent(beat=0.0, time_signature=config.time_signature),
        ),
        metadata={
            "generator": "phase1-poc",
            "pattern": config.pattern,
            "progression": list(config.progression),
            "intro_chords": segment_chords.get("intro", []),
            "body_chords": segment_chords.get("body", []),
            "outro_chords": segment_chords.get("outro", []),
            "bar_beats": bar_beats,
            "total_bars": total_bars,
        },
    )
    score.validate()
    return score


def _track(
    index: int,
    hand: Hand,
    program: int,
    notes: list[MusicNote],
    control_changes: tuple = (),
) -> Track:
    ordered = tuple(sorted(notes, key=lambda note: (note.start_beat, note.pitch)))
    return Track(
        index=index,
        name=f"{hand.value}_hand",
        program=program,
        hand=hand,
        notes=ordered,
        control_changes=control_changes,
    )


def generate(
    config: PocConfig,
    *,
    render: bool = True,
    midi_dir: str | Path = DEFAULT_MIDI_DIR,
    wav_dir: str | Path = DEFAULT_AUDIO_DIR,
) -> ScoreBuildResult:
    """Build the score, write MIDI, optionally render and validate the WAV."""
    score = build_score(config)

    midi_path = Path(midi_dir) / f"{score.song_id}.mid"
    write_midi(score, midi_path)

    wav_path: Path | None = None
    if render:
        wav_path = Path(wav_dir) / f"{score.song_id}.wav"
        result: RenderResult = render_midi_to_wav(
            midi_path,
            wav_path,
            soundfont=config.soundfont,
            sample_rate=config.sample_rate,
            gain=config.gain,
            normalize=config.normalize,
            trim_to_seconds=score.duration_seconds if config.trim_tail else None,
        )
        verify_expected_duration(result.info, score.duration_seconds, tolerance=1.0)

    return ScoreBuildResult(score=score, midi_path=str(midi_path), wav_path=str(wav_path) if wav_path else None)


def build_score_from_musicxml(
    parsed: SongScore,
    *,
    pattern: str = "arpeggio",
    intro_bars: int = 4,
    outro_bars: int = 4,
    analysis: ChordAnalysis | None = None,
    body_repeats: int = 1,
    song_sections: bool = False,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    tempo: float | None = None,
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
    interlude_development: str = "quote",
) -> SongScore:
    """Turn a parsed MusicXML score into a performable accompaniment.

    Minor keys are supported in natural or harmonic minor.  When ``analysis`` is
    omitted the chords are inferred; pass a manually edited
    :class:`ChordAnalysis` to arrange the user's correction instead.
    """
    if parsed.arrangement.pattern != "none":
        raise ValueError("expected an unarranged score produced by the MusicXML parser")
    if analysis is None:
        analysis = analyze_chords(parsed)
    return build_score_from_analysis(
        parsed,
        analysis,
        pattern=pattern,
        intro_bars=intro_bars,
        outro_bars=outro_bars,
        body_repeats=body_repeats,
        song_sections=song_sections,
        expression=expression,
        melody_mode=melody_mode,
        emotion=emotion,
        tempo=tempo,
        motif_sections=motif_sections,
        global_density=global_density,
        interlude_bars=interlude_bars,
    )


def _repeat_window(
    chords: Sequence[Chord],
    *,
    pattern_beats: float,
    window_start: float,
    window_beats: float,
) -> list[Chord]:
    """Copy a chord pattern into an arbitrary window on the absolute timeline."""
    if not chords or pattern_beats <= 0 or window_beats <= 0:
        return []
    result: list[Chord] = []
    rep = max(0, int(window_start // pattern_beats))
    while rep * pattern_beats < window_start + window_beats - EPS:
        for chord in chords:
            start = rep * pattern_beats + chord.start_beat
            end = start + chord.duration
            if end <= window_start + EPS or start >= window_start + window_beats - EPS:
                continue
            clipped_start = max(start, window_start)
            clipped_end = min(end, window_start + window_beats)
            result.append(
                replace(
                    chord,
                    start_beat=clipped_start - window_start,
                    duration=clipped_end - clipped_start,
                )
            )
        rep += 1
    return result


def _song_intro(
    body: Sequence[Chord],
    *,
    pattern_beats: float,
    window_beats: float,
) -> list[Chord]:
    """Use the song's opening bars as the intro instead of a generic cadence."""
    if window_beats <= 0:
        return []
    return _repeat_window(
        body, pattern_beats=pattern_beats, window_start=0.0, window_beats=window_beats
    )


def _closing_phrase_intro_chords(
    body: Sequence[Chord],
    *,
    source_start: float,
    source_end: float,
    window_beats: float,
) -> list[Chord]:
    """Extract intro chords matching the closing 1-2 phrases aligned to ``window_beats``."""
    if not body or window_beats <= 0 or source_end <= source_start:
        return []
    src_dur = source_end - source_start
    if src_dur >= window_beats - EPS:
        start = max(source_start, source_end - window_beats)
        return _repeat_window(
            body,
            pattern_beats=max(source_end, sum(c.duration for c in body)),
            window_start=start,
            window_beats=window_beats,
        )
    lead_pad = window_beats - src_dur
    result: list[Chord] = []
    first_chord = next(
        (c for c in body if c.end_beat > source_start + EPS),
        body[0],
    )
    if lead_pad > EPS:
        result.append(replace(first_chord, start_beat=0.0, duration=lead_pad))
    for chord in body:
        if chord.end_beat <= source_start + EPS or chord.start_beat >= source_end - EPS:
            continue
        clipped_start = max(chord.start_beat, source_start)
        clipped_end = min(chord.end_beat, source_end)
        if clipped_end > clipped_start + EPS:
            result.append(
                replace(
                    chord,
                    start_beat=lead_pad + (clipped_start - source_start),
                    duration=clipped_end - clipped_start,
                )
            )
    return result


def _song_outro(
    body: Sequence[Chord],
    *,
    pattern_beats: float,
    window_beats: float,
    last_bar_duration: float,
    tonic: int,
    start_beat: float,
    tonic_quality: str = "maj",
) -> list[Chord]:
    """Use the song's closing bars and resolve the last bar to the tonic."""
    if window_beats <= 0:
        return []
    window_start = max(0.0, pattern_beats - window_beats)
    chords = _repeat_window(
        body, pattern_beats=pattern_beats, window_start=window_start, window_beats=window_beats
    )
    last_start = max(0.0, window_beats - last_bar_duration)
    chords = [chord for chord in chords if chord.start_beat < last_start - EPS]
    chords.append(
        Chord(
            symbol=chord_symbol(tonic, tonic_quality),
            root_pc=tonic,
            quality=tonic_quality,
            start_beat=last_start,
            duration=last_bar_duration,
        )
    )
    return [replace(chord, start_beat=start_beat + chord.start_beat) for chord in chords]


def _generic_section(
    tonic: int,
    *,
    bars: Sequence[BarPosition],
    intro: bool,
    mode: str,
) -> list[Chord]:
    """Build a cadence on the real bar grid (pickup/irregular aware)."""
    if not bars:
        return []
    template = (
        build_intro(tonic, bars=len(bars), bar_beats=1.0, start_beat=0.0, mode=mode)
        if intro
        else build_outro(tonic, bars=len(bars), bar_beats=1.0, start_beat=0.0, mode=mode)
    )
    return [
        replace(chord, start_beat=bar.start_beat, duration=bar.duration)
        for chord, bar in zip(template, bars, strict=False)
    ]


def _arrangement_bars(
    timeline: ScoreTimeline,
    *,
    intro_bars: int,
    body_repeats: int,
    outro_bars: int,
    interlude_bars: int = 0,
    intro_source_bars: tuple[int, int] | None = None,
) -> tuple[
    list[BarPosition],
    list[BarPosition],
    list[BarPosition],
    list[BarPosition],
    list[BarPosition],
]:
    """Return intro/body/interlude/outro bar windows on the arranged timeline."""
    source = list(timeline.bars)
    if not source:
        raise ValueError("the parsed score has no measures")
    def take(count: int, *, from_end: bool = False) -> list[BarPosition]:
        if count <= 0:
            return []
        return [
            source[(len(source) - count + index) % len(source)]
            if from_end
            else source[index % len(source)]
            for index in range(count)
        ]

    if intro_source_bars is not None and intro_bars > 0:
        s_bar, e_bar = intro_source_bars
        selected = [b for b in source if s_bar <= b.bar <= e_bar]
        if selected:
            if len(selected) >= intro_bars:
                intro_source = selected[-intro_bars:]
            else:
                pad = [selected[0]] * (intro_bars - len(selected))
                intro_source = [*pad, *selected]
        else:
            intro_source = take(intro_bars)
    else:
        intro_source = take(intro_bars)
    outro_source = take(outro_bars, from_end=True)
    body_source = source

    def shifted(
        items: Sequence[BarPosition], start: float, bar_offset: int = 0
    ) -> list[BarPosition]:
        result: list[BarPosition] = []
        cursor = start
        for index, item in enumerate(items, start=1):
            result.append(
                replace(
                    item,
                    bar=bar_offset + index,
                    start_beat=cursor,
                    is_pickup=bool(item.is_pickup and not result),
                )
            )
            cursor += item.duration
        return result

    intro = shifted(intro_source, 0.0)
    body: list[BarPosition] = []
    cursor = sum(item.duration for item in intro)
    for _repeat in range(body_repeats):
        for item in body_source:
            body.append(
                replace(
                    item,
                    bar=len(intro) + len(body) + 1,
                    start_beat=cursor + (item.start_beat - body_source[0].start_beat),
                )
            )
        cursor += timeline.total_beats
    interlude_source = take(interlude_bars, from_end=True)
    interlude = shifted(
        interlude_source, cursor, bar_offset=len(intro) + len(body)
    )
    cursor += sum(item.duration for item in interlude)
    outro = shifted(
        outro_source,
        cursor,
        bar_offset=len(intro) + len(body) + len(interlude),
    )
    return intro, body, interlude, outro, [*intro, *body, *interlude, *outro]


def _copy_events(
    events: Sequence[Any], segments: Sequence[tuple[float, float, float]]
) -> tuple[Any, ...]:
    """Copy score events into intro/body-repeat/outro source windows."""
    copied: list[Any] = []
    for target_start, source_start, duration in segments:
        if duration <= EPS:
            continue
        selected = [
            event
            for event in events
            if source_start - EPS <= event.beat < source_start + duration - EPS
        ]
        if not selected and events:
            prior = [event for event in events if event.beat <= source_start + EPS]
            if prior:
                selected = [prior[-1]]
        for event in selected:
            copied.append(
                replace(event, beat=target_start + (event.beat - source_start))
            )
    return tuple(copied)


def _apply_phrase_expression(
    notes: Sequence[MusicNote],
    phrase_plan: ArrangementPlan,
    global_plan: GlobalArrangementPlan,
    *,
    bar_beats: float,
    emotion: str,
) -> tuple[MusicNote, ...]:
    """Apply source-phrase dynamics and articulation to generic patterns."""
    expression = build_expression_plan(phrase_plan, bar_beats=bar_beats, emotion=emotion)
    if not expression.phrases:
        return tuple(notes)
    by_index = {item.phrase_index: item for item in expression.phrases}
    result: list[MusicNote] = []
    for note in notes:
        gphrase = global_plan.phrase_at_beat(note.start_beat)
        item = by_index.get(gphrase.source_phrase) if gphrase is not None else None
        if item is None:
            result.append(note)
            continue
        velocity = max(1, min(127, round(note.velocity * (0.82 + 0.36 * item.dynamic))))
        duration = note.duration
        if item.articulation == "staccato":
            duration = max(0.05, duration * 0.78)
        result.append(replace(note, velocity=velocity, duration=duration))
    return tuple(result)


def _measures_from_bars(
    bars: Sequence[BarPosition], notes: Sequence[MusicNote]
) -> tuple[Measure, ...]:
    measures = tuple(
        Measure(
            measure_number=bar.bar,
            start_beat=bar.start_beat,
            duration=bar.duration,
            time_signature=bar.time_signature,
        )
        for bar in bars
    )
    return with_measure_notes(measures, notes)


def _expand_fermata_for_performance(
    parsed: SongScore,
    analysis: ChordAnalysis,
) -> tuple[SongScore, ChordAnalysis]:
    """Extend each fermata note by one full extra measure for playback/arrangement."""
    if not any(note.fermata for note in parsed.notes):
        return parsed, analysis

    insertions: list[tuple[int, float, float, TimeSignature]] = []
    fermata_bar_for_note: dict[int, tuple[float, float]] = {}
    for measure in parsed.measures:
        bar_ts = measure.time_signature or parsed.time_signature
        bar_fermatas = [
            (idx, note)
            for idx, note in enumerate(parsed.notes)
            if note.fermata
            and measure.start_beat - EPS <= note.start_beat < measure.end_beat - EPS
        ]
        if not bar_fermatas:
            continue
        extra = float(bar_ts.bar_beats)
        insert_point = max(note.end_beat for _, note in bar_fermatas)
        insertions.append((measure.measure_number, insert_point, extra, bar_ts))
        for idx, _ in bar_fermatas:
            fermata_bar_for_note[idx] = (insert_point, extra)

    if not insertions:
        return parsed, analysis

    def _shift_at(t: float) -> float:
        return sum(extra for _, pt, extra, _ in insertions if t >= pt - EPS)

    new_notes: list[MusicNote] = []
    for idx, note in enumerate(parsed.notes):
        info = fermata_bar_for_note.get(idx)
        if info is not None:
            pt, extra = info
            shift_before = sum(e for _, p, e, _ in insertions if p < pt - EPS)
            new_notes.append(
                replace(
                    note,
                    start_beat=note.start_beat + shift_before,
                    duration=note.duration + extra,
                )
            )
        else:
            new_notes.append(
                replace(note, start_beat=note.start_beat + _shift_at(note.start_beat))
            )

    new_rests = tuple(
        replace(rest, start_beat=rest.start_beat + _shift_at(rest.start_beat))
        for rest in parsed.rests
    )

    insert_map = {m_num: (pt, extra, ts) for m_num, pt, extra, ts in insertions}
    raw_measures: list[Measure] = []
    shift_m = 0.0
    for measure in parsed.measures:
        new_m = Measure(
            measure_number=len(raw_measures) + 1,
            start_beat=measure.start_beat + shift_m,
            duration=measure.duration,
            source_measure_number=measure.source_measure_number,
            time_signature=measure.time_signature,
        )
        raw_measures.append(new_m)
        if measure.measure_number in insert_map:
            _pt, extra, ts = insert_map[measure.measure_number]
            raw_measures.append(
                Measure(
                    measure_number=len(raw_measures) + 1,
                    start_beat=new_m.end_beat,
                    duration=extra,
                    source_measure_number=measure.source_measure_number,
                    time_signature=ts,
                )
            )
            shift_m += extra

    new_measures = with_measure_notes(raw_measures, new_notes)

    new_tempo_map = tuple(
        replace(mark, beat=0.0 if abs(mark.beat) <= EPS else mark.beat + _shift_at(mark.beat))
        for mark in parsed.tempo_map
    )
    new_key_events = tuple(
        replace(ev, beat=0.0 if abs(ev.beat) <= EPS else ev.beat + _shift_at(ev.beat))
        for ev in parsed.key_signature_events
    )
    new_time_events = tuple(
        replace(ev, beat=0.0 if abs(ev.beat) <= EPS else ev.beat + _shift_at(ev.beat))
        for ev in parsed.time_signature_events
    )

    new_events = list(analysis.events)
    for _m_num, pt, extra, _ts in reversed(insertions):
        updated_events: list[ChordEvent] = []
        inserted = False
        for ev in new_events:
            if ev.end_beat <= pt + EPS:
                updated_events.append(ev)
                if not inserted and abs(ev.end_beat - pt) <= EPS:
                    updated_events.append(replace(ev, start_beat=pt, duration=extra))
                    inserted = True
            elif ev.start_beat < pt - EPS:
                updated_events.append(replace(ev, duration=ev.duration + extra))
                inserted = True
            else:
                if not inserted:
                    template = updated_events[-1] if updated_events else ev
                    updated_events.append(replace(template, start_beat=pt, duration=extra))
                    inserted = True
                updated_events.append(replace(ev, start_beat=ev.start_beat + extra))
        if not inserted and updated_events:
            last_ev = updated_events[-1]
            updated_events.append(replace(last_ev, start_beat=last_ev.end_beat, duration=extra))
        new_events = updated_events

    new_metadata = dict(parsed.metadata)
    insert_bars = [m_num for m_num, _, _, _ in insertions]
    if isinstance(new_metadata.get("segments"), list):
        shifted_segments = []
        for seg in new_metadata["segments"]:
            if not isinstance(seg, dict):
                shifted_segments.append(seg)
                continue
            seg_copy = dict(seg)
            try:
                sb = int(seg_copy.get("start_bar", 0))
                eb = int(seg_copy.get("end_bar", 0))
                if sb > 0:
                    seg_copy["start_bar"] = sb + sum(1 for b in insert_bars if b < sb)
                if eb > 0:
                    seg_copy["end_bar"] = eb + sum(1 for b in insert_bars if b <= eb)
            except (TypeError, ValueError):
                pass
            shifted_segments.append(seg_copy)
        new_metadata["segments"] = shifted_segments
    if isinstance(new_metadata.get("lyrics"), list):
        shifted_lyrics = []
        for item in new_metadata["lyrics"]:
            if not isinstance(item, dict):
                shifted_lyrics.append(item)
                continue
            item_copy = dict(item)
            try:
                bar_num = int(item_copy.get("bar", 0))
                if bar_num > 0:
                    item_copy["bar"] = bar_num + sum(1 for b in insert_bars if b < bar_num)
            except (TypeError, ValueError):
                pass
            shifted_lyrics.append(item_copy)
        new_metadata["lyrics"] = shifted_lyrics
    new_metadata["fermata_expanded_bars"] = insert_bars

    expanded_score = replace(
        parsed,
        measures=new_measures,
        notes=tuple(new_notes),
        rests=new_rests,
        tempo_map=new_tempo_map,
        key_signature_events=new_key_events,
        time_signature_events=new_time_events,
        metadata=new_metadata,
    )
    expanded_analysis = replace(analysis, events=tuple(new_events))
    return expanded_score, expanded_analysis


def build_score_from_analysis(
    parsed: SongScore,
    analysis: ChordAnalysis,
    *,
    pattern: str = "arpeggio",
    intro_bars: int = 4,
    outro_bars: int = 4,
    tempo: float | None = None,
    body_repeats: int = 1,
    song_sections: bool = False,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
    interlude_development: str = "quote",
) -> SongScore:
    """Arrange an explicit chord analysis (automatic or manually corrected).

    ``expression`` applies phrase dynamics, cadence fills and sustain-pedal CC64
    to the texture pattern.  ``melody_mode="guide"`` keeps the right-hand melody
    only at phrase/cadence entries and fills the other bars with chord texture.

    Windows may be shorter or longer than a measure (M5.4 split-window editing),
    as long as they start at beat 0 and cover the parsed score without gaps.
    """
    if parsed.arrangement.pattern != "none":
        raise ValueError("expected an unarranged score produced by the MusicXML parser")
    if not parsed.notes:
        raise ValueError("the parsed score contains no notes")
    if intro_bars < 0 or outro_bars < 0 or interlude_bars < 0:
        raise ValueError("intro/interlude/outro bar counts must be >= 0")
    if body_repeats < 1:
        raise ValueError("body_repeats must be >= 1")
    if melody_mode not in ("throughout", "guide"):
        raise ValueError("melody_mode must be 'throughout' or 'guide'")
    if emotion not in EMOTION_KEYS:
        raise ValueError(
            "emotion must be one of " + ", ".join(EMOTION_KEYS) + f", got {emotion!r}"
        )
    profile = get_emotion(emotion)
    if tempo is not None and tempo <= 0:
        raise ValueError("tempo must be > 0")
    resolved_tempo = resolve_tempo(parsed.tempo, profile, tempo)
    if analysis.events and abs(analysis.events[0].start_beat) > EPS:
        raise ValueError("the first chord window must start at beat 0")
    for previous, current in pairwise(analysis.events):
        if abs(previous.end_beat - current.start_beat) > EPS:
            raise ValueError(
                "chord windows must be contiguous "
                f"(gap between {previous.end_beat:g} and {current.start_beat:g})"
            )
    if analysis.events and abs(analysis.events[-1].end_beat - parsed.total_beats) > EPS:
        raise ValueError(
            "chord windows must cover the parsed score "
            f"({analysis.events[-1].end_beat:g} vs {parsed.total_beats:g} beats)"
        )

    parsed, analysis = _expand_fermata_for_performance(parsed, analysis)

    timeline = parsed.timeline()
    if not timeline.bars:
        raise ValueError("the parsed score has no measures")
    bar_beats = timeline.bars[0].time_signature.bar_beats
    tonic, key_mode = parse_key_name(parsed.key)
    mode = analysis_mode(parsed)

    body_source = analysis.to_chords()
    if not body_source:
        raise ValueError("chord inference produced no bars")
    phrase_plan = build_arrangement_plan(parsed, analysis=analysis)
    use_closing_phrase_intro = (
        intro_bars > 0
        and not has_explicit_intro(parsed)
        and (song_sections or parsed.metadata.get("source_type") == "jianpu")
    )
    closing_intro_window = (
        select_closing_intro_window(parsed, phrase_plan, target_bars=intro_bars)
        if use_closing_phrase_intro
        else None
    )
    (
        intro_bars_list,
        body_bars_list,
        interlude_bars_list,
        outro_bars_list,
        all_bars,
    ) = _arrangement_bars(
        timeline,
        intro_bars=intro_bars,
        body_repeats=body_repeats,
        outro_bars=outro_bars,
        interlude_bars=interlude_bars,
        intro_source_bars=(
            (closing_intro_window[0], closing_intro_window[1])
            if closing_intro_window is not None
            else None
        ),
    )
    body_bars = len(body_bars_list) // body_repeats
    global_plan = build_global_plan(
        parsed,
        phrase_plan,
        intro_bars=intro_bars,
        body_repeats=body_repeats,
        outro_bars=outro_bars,
        pattern=pattern,
        emotion=emotion,
        melody_mode=melody_mode,
        interlude_bars=interlude_bars,
    )
    body_start = sum(bar.duration for bar in intro_bars_list)
    body: list[Chord] = []
    for repeat_index in range(body_repeats):
        offset = body_start + repeat_index * parsed.total_beats
        body.extend(
            replace(chord, start_beat=offset + chord.start_beat) for chord in body_source
        )
    interlude_start = body_start + body_repeats * parsed.total_beats
    interlude = _generic_section(
        tonic, bars=interlude_bars_list, intro=False, mode=mode
    )
    outro_start = interlude_start + sum(bar.duration for bar in interlude_bars_list)
    if closing_intro_window is not None:
        intro = _closing_phrase_intro_chords(
            body_source,
            source_start=closing_intro_window[2],
            source_end=closing_intro_window[3],
            window_beats=body_start,
        )
    elif song_sections:
        intro = _song_intro(
            body_source,
            pattern_beats=parsed.total_beats,
            window_beats=body_start,
        )
    else:
        intro = _generic_section(tonic, bars=intro_bars_list, intro=True, mode=mode)
    if song_sections:
        outro = _song_outro(
            body_source,
            pattern_beats=parsed.total_beats,
            window_beats=sum(bar.duration for bar in outro_bars_list),
            last_bar_duration=outro_bars_list[-1].duration if outro_bars_list else bar_beats,
            tonic=tonic,
            start_beat=outro_start,
            tonic_quality="min" if key_mode == "minor" else "maj",
        )
    else:
        outro = _generic_section(tonic, bars=outro_bars_list, intro=False, mode=mode)
    chords = [*intro, *body, *interlude, *outro]

    arrangement = ArrangementConfig(
        pattern=pattern,
        intro_bars=intro_bars,
        body_bars=body_bars * body_repeats,
        interlude_bars=interlude_bars,
        outro_bars=outro_bars,
        expression=expression,
        melody_mode=melody_mode,
        emotion=emotion,
    )
    density_by_chord: list[float] | None = None
    if global_density and pattern != TEXTURE_PATTERN:
        density_by_chord = []
        for chord in chords:
            bar = next(
                (
                    item.bar
                    for item in all_bars
                    if item.start_beat - EPS <= chord.start_beat < item.end_beat - EPS
                ),
                None,
            )
            section = global_plan.section_at_bar(bar) if bar is not None else None
            density_by_chord.append(float(section.density) if section else 1.0)

    texture = None
    if pattern == TEXTURE_PATTERN:
        texture = arrange_texture(
            parsed,
            analysis,
            chords,
            intro_bars=intro_bars,
            body_bars=body_bars,
            outro_bars=outro_bars,
            body_repeats=body_repeats,
            bar_beats=bar_beats,
            interlude_bars=interlude_bars,
            bar_windows=all_bars,
            expression=expression,
            melody_mode=melody_mode,
            segments=tuple(parsed.metadata.get("segments", ())),
            emotion=emotion,
            motif_sections=motif_sections,
            interlude_development=interlude_development,
            song_sections=song_sections,
        )
        notes = list(texture.notes)
    else:
        is_compound_68 = (
            parsed.time_signature.numerator == 6
            and parsed.time_signature.denominator == 8
        )
        is_triple_34 = (
            parsed.time_signature.numerator == 3
            and parsed.time_signature.denominator == 4
        )
        notes = []
        if intro:
            notes.extend(
                replace(n, role="intro", source="arranger")
                for n in arrange_progression(
                    intro,
                    arrangement,
                    velocity_scale=_INTRO_VELOCITY_SCALE * profile.velocity_scale,
                    densities=density_by_chord,
                    is_compound_68=is_compound_68,
                    is_triple_34=is_triple_34,
                )
            )
        notes.extend(
            replace(n, role="accompaniment", source="arranger")
            for n in arrange_progression(
                body,
                arrangement,
                velocity_scale=_BODY_VELOCITY_SCALE * profile.velocity_scale,
                final_chord=outro_bars == 0 and not interlude,
                densities=density_by_chord,
                is_compound_68=is_compound_68,
                is_triple_34=is_triple_34,
            )
        )
        if interlude:
            notes.extend(
                replace(n, role="interlude", source="arranger")
                for n in arrange_progression(
                    interlude,
                    arrangement,
                    velocity_scale=_BODY_VELOCITY_SCALE * profile.velocity_scale,
                    densities=density_by_chord,
                    is_compound_68=is_compound_68,
                    is_triple_34=is_triple_34,
                )
            )
        if outro:
            notes.extend(
                replace(n, role="outro", source="arranger")
                for n in arrange_progression(
                    outro,
                    arrangement,
                    velocity_scale=_OUTRO_VELOCITY_SCALE,
                    final_chord=True,
                    densities=density_by_chord,
                    is_compound_68=is_compound_68,
                    is_triple_34=is_triple_34,
                )
            )
        notes = apply_global_dynamics(notes, global_plan)
        if expression:
            notes = list(
                _apply_phrase_expression(
                    notes,
                    phrase_plan,
                    global_plan,
                    bar_beats=bar_beats,
                    emotion=emotion,
                )
            )

    measures = _measures_from_bars(all_bars, notes)
    by_hand = split_by_hand(notes)
    tracks = (
        _track(0, Hand.RIGHT, arrangement.program, by_hand[Hand.RIGHT]),
        _track(
            1,
            Hand.LEFT,
            arrangement.program,
            by_hand[Hand.LEFT],
            (
                texture.pedal_events
                if texture is not None
                else (
                    _pedal_events(chords, all_bars[-1].end_beat)
                    if expression
                    else ()
                )
            ),
        ),
    )

    sections: list[Section] = []
    cursor = 1
    section_counts: list[tuple[str, int]] = [("intro", len(intro_bars_list))]
    for repeat_index in range(body_repeats):
        name = "body" if repeat_index == 0 else f"body_{repeat_index + 1}"
        section_counts.append((name, body_bars))
    section_counts.append(("interlude", len(interlude_bars_list)))
    section_counts.append(("outro", len(outro_bars_list)))
    for name, count in section_counts:
        if count:
            sections.append(Section(name=name, start_bar=cursor, end_bar=cursor + count - 1))
            cursor += count

    intro_duration = sum(bar.duration for bar in intro_bars_list)
    outro_duration = sum(bar.duration for bar in outro_bars_list)
    body_segments: list[tuple[float, float, float]] = [
        (body_start + repeat_index * parsed.total_beats, 0.0, parsed.total_beats)
        for repeat_index in range(body_repeats)
    ]
    song_segments = list(body_segments)
    if song_sections and intro_duration > 0:
        song_segments.insert(0, (0.0, 0.0, intro_duration))
    if song_sections and outro_duration > 0:
        song_segments.append(
            (outro_start, parsed.total_beats - outro_duration, outro_duration)
        )

    source_tempo = parsed.tempo_map or (TempoMark(beat=0.0, bpm=float(parsed.tempo)),)
    tempo_map = list(_copy_events(source_tempo, song_segments if song_sections else body_segments))
    if not song_sections:
        tempo_map.insert(0, TempoMark(beat=0.0, bpm=float(source_tempo[0].bpm)))
        if interlude:
            tempo_map.append(
                TempoMark(beat=interlude_start, bpm=float(source_tempo[-1].bpm))
            )
        if outro_duration > 0:
            tempo_map.append(
                TempoMark(beat=outro_start, bpm=float(source_tempo[-1].bpm))
            )
    if not tempo_map:
        tempo_map = [TempoMark(beat=0.0, bpm=float(parsed.tempo))]
    if tempo is not None or profile.recommended_tempo is not None:
        tempo_map = [TempoMark(beat=0.0, bpm=float(resolved_tempo))]
    tempo_map.sort(key=lambda mark: mark.beat)
    deduped: list[TempoMark] = []
    for mark in tempo_map:
        if not deduped or abs(mark.bpm - deduped[-1].bpm) > 1e-9:
            deduped.append(mark)
    tempo_map_tuple = tuple(deduped)

    key_source = parsed.key_signature_events or (
        KeySignatureEvent(
            beat=0.0,
            tonic=tonic,
            mode="major" if key_mode == "major" else "minor",
            fifths=key_fifths(tonic, mode),
        ),
    )
    key_events_list = list(_copy_events(key_source, song_segments if song_sections else body_segments))
    if not song_sections:
        if intro_duration > 0:
            key_events_list.insert(0, replace(key_source[0], beat=0.0))
        if interlude:
            key_events_list.append(replace(key_source[-1], beat=interlude_start))
        if outro_duration > 0:
            key_events_list.append(replace(key_source[-1], beat=outro_start))
    key_events = tuple(key_events_list) or tuple(key_source[:1])

    time_source = parsed.time_signature_events
    if not time_source:
        time_events_from_bars: list[TimeSignatureEvent] = []
        previous_ts: TimeSignature | None = None
        for bar in timeline.bars:
            if previous_ts is None or bar.time_signature != previous_ts:
                time_events_from_bars.append(
                    TimeSignatureEvent(beat=bar.start_beat, time_signature=bar.time_signature)
                )
                previous_ts = bar.time_signature
        time_source = tuple(time_events_from_bars)
    time_events_list = list(_copy_events(time_source, song_segments if song_sections else body_segments))
    if not song_sections:
        if intro_duration > 0:
            time_events_list.insert(0, replace(time_source[0], beat=0.0))
        if interlude:
            time_events_list.append(replace(time_source[-1], beat=interlude_start))
        if outro_duration > 0:
            time_events_list.append(replace(time_source[-1], beat=outro_start))
    time_events = tuple(time_events_list) or (
        TimeSignatureEvent(beat=0.0, time_signature=parsed.time_signature),
    )

    score = SongScore(
        song_id=f"{parsed.song_id}-{pattern}",
        title=f"{parsed.title} - {pattern}",
        key=parsed.key,
        tempo=float(tempo_map_tuple[0].bpm),
        time_signature=parsed.time_signature,
        tempo_map=tempo_map_tuple,
        measures=measures,
        sections=tuple(sections),
        chords=tuple(chords),
        tracks=tracks,
        arrangement=arrangement,
        notes=tuple(notes),
        parts=(),
        key_signature_events=key_events,
        time_signature_events=time_events,
        metadata={
            "generator": "musicxml-integration",
            "source_path": parsed.metadata.get("source_path"),
            "pattern": pattern,
            "source_bars": len(parsed.measures),
            "body_chords": [chord.symbol for chord in body],
            "body_repeats": body_repeats,
            "song_sections": song_sections,
            "interlude_bars": interlude_bars,
            "interlude_development": interlude_development,
            "bar_beats": bar_beats,
            "analysis_mode": mode,
            "chord_digest": analysis.digest,
            "segments": list(parsed.metadata.get("segments", ())),
            "expression": expression,
            "melody_mode": melody_mode,
            "emotion": emotion,
            "emotion_label": profile.label,
            "motif_sections": motif_sections,
            "global_density": global_density,
            "recommended_tempo": profile.recommended_tempo,
            "tempo_source": tempo_source(profile, tempo),
            "global_plan": global_plan.as_dict(),
            **(
                {"fermata_expanded_bars": list(parsed.metadata["fermata_expanded_bars"])}
                if parsed.metadata.get("fermata_expanded_bars")
                else {}
            ),
            **(
                {
                    "texture": {
                        "melody_notes": len(texture.melody),
                        "accompaniment_notes": len(texture.accompaniment),
                        "right_hand_comp_notes": len(texture.right_hand_comp),
                        "legato_notes": texture.legato_notes,
                        "phrases": len(texture.plan.phrases),
                        "melody_mode": texture.melody_mode,
                        "guide_bars": list(texture.guide_bars),
                        "fills": sum(
                            1 for item in (texture.expression.phrases if texture.expression else ())
                            if item.fill != "none"
                        ),
                        "pedal_events": len(texture.pedal_events),
                        "emotion": texture.emotion,
                        "motif_notes": len(texture.motif_notes),
                        "intro_source": texture.intro_source,
                        "interlude_source": texture.interlude_source,
                        "expression": (
                            [
                                {
                                    "phrase": item.phrase_index,
                                    "dynamic": item.dynamic,
                                    "articulation": item.articulation,
                                    "pedal": item.pedal,
                                    "fill": item.fill,
                                }
                                for item in texture.expression.phrases
                            ]
                            if texture.expression
                            else []
                        ),
                    }
                }
                if texture is not None
                else {}
            ),
        },
    )
    score.validate()
    return score


def plan_from_musicxml(
    path: str | Path,
    *,
    phrase_bars: int = 4,
) -> ArrangementPlan:
    """Parse a MusicXML score and return an analysis-only arrangement plan.

    No MIDI or WAV is written.  Chords annotated in the MusicXML are kept;
    otherwise :func:`analyze_chords` supplies the harmony.
    """
    from backend.music.musicxml_parser import parse_musicxml

    parsed = parse_musicxml(path)
    if parsed.errors or parsed.song_score is None:
        details = "; ".join(parsed.errors) or "no score was produced"
        raise ValueError(f"MusicXML parse failed: {details}")

    plan = build_arrangement_plan(parsed.song_score, phrase_bars=phrase_bars)
    warnings = tuple(
        dict.fromkeys(
            [
                *plan.warnings,
                *(f"source: {warning}" for warning in parsed.warnings),
            ]
        )
    )
    return replace(plan, warnings=warnings)


def plan_from_jianpu(
    image: str | Path,
    *,
    base_octave: int = 3,
    key: str | None = None,
    tempo: float | None = None,
    phrase_bars: int = 4,
) -> ArrangementPlan:
    """Recognise a jianpu image and return an analysis-only plan.

    The recogniser's printed-chord grid (or inferred chords) is used as the
    harmony source.  No MIDI or WAV is written.
    """
    from backend.omr.jianpu_recognition import JianpuRecognitionError, recognize_jianpu

    try:
        recognition = recognize_jianpu(
            image,
            base_octave=base_octave,
            key=key,
            tempo=tempo,
        )
    except JianpuRecognitionError as exc:
        raise ValueError(f"jianpu recognition failed: {exc}") from exc
    if recognition.song_score is None:
        details = "; ".join(recognition.errors) or "no score was produced"
        raise ValueError(f"jianpu recognition failed: {details}")

    recognized, _ = _extend_incomplete_final_bar(recognition.song_score)
    plan = build_arrangement_plan(recognized, phrase_bars=phrase_bars)
    warnings = tuple(
        dict.fromkeys(
            [
                *plan.warnings,
                *(f"recognition: {warning}" for warning in recognition.warnings),
            ]
        )
    )
    return replace(plan, warnings=warnings)


def generate_from_musicxml(
    path: str | Path,
    *,
    pattern: str = "arpeggio",
    intro_bars: int = 4,
    outro_bars: int = 4,
    analysis: ChordAnalysis | None = None,
    body_repeats: int = 1,
    song_sections: bool = False,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    tempo: float | None = None,
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
    render: bool = True,
    midi_dir: str | Path = DEFAULT_MIDI_DIR,
    wav_dir: str | Path = DEFAULT_AUDIO_DIR,
    soundfont: str | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    gain: float = DEFAULT_GAIN,
    normalize: bool = True,
    trim_tail: bool = False,
) -> ScoreBuildResult:
    """MusicXML -> SongScore -> accompaniment -> MIDI (-> WAV) in one call.

    Pass ``analysis`` (possibly edited through
    :mod:`backend.music.chord_editing`) to render a corrected chord line.
    """
    from backend.music.musicxml_parser import parse_musicxml

    parsed = parse_musicxml(path)
    if parsed.errors or parsed.song_score is None:
        details = "; ".join(parsed.errors) or "no score was produced"
        raise ValueError(f"MusicXML parse failed: {details}")

    score = build_score_from_musicxml(
        parsed.song_score,
        pattern=pattern,
        intro_bars=intro_bars,
        outro_bars=outro_bars,
        analysis=analysis,
        body_repeats=body_repeats,
        song_sections=song_sections,
        expression=expression,
        melody_mode=melody_mode,
        emotion=emotion,
        tempo=tempo,
        motif_sections=motif_sections,
        global_density=global_density,
        interlude_bars=interlude_bars,
    )
    score.metadata["source_warnings"] = list(parsed.warnings)
    score.metadata["source_statistics"] = {
        "part_count": parsed.statistics.part_count,
        "measure_count": parsed.statistics.measure_count,
        "note_count": parsed.statistics.note_count,
        "rest_count": parsed.statistics.rest_count,
        "tied_note_count": parsed.statistics.tied_note_count,
        "duration_beats": parsed.statistics.duration_beats,
    }

    midi_path = Path(midi_dir) / f"{score.song_id}.mid"
    write_midi(score, midi_path)

    wav_path: Path | None = None
    if render:
        wav_path = Path(wav_dir) / f"{score.song_id}.wav"
        result: RenderResult = render_midi_to_wav(
            midi_path,
            wav_path,
            soundfont=soundfont,
            sample_rate=sample_rate,
            gain=gain,
            normalize=normalize,
            trim_to_seconds=score.duration_seconds if trim_tail else None,
        )
        verify_expected_duration(result.info, score.duration_seconds, tolerance=1.0)

    return ScoreBuildResult(
        score=score,
        midi_path=str(midi_path),
        wav_path=str(wav_path) if wav_path else None,
    )


def generate_from_image(
    image: str | Path,
    *,
    pattern: str = "arpeggio",
    intro_bars: int = 4,
    outro_bars: int = 4,
    body_repeats: int = 1,
    song_sections: bool = False,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    tempo: float | None = None,
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
    render: bool = True,
    midi_dir: str | Path = DEFAULT_MIDI_DIR,
    wav_dir: str | Path = DEFAULT_AUDIO_DIR,
    soundfont: str | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    gain: float = DEFAULT_GAIN,
    normalize: bool = True,
    trim_tail: bool = False,
    work_dir: str | Path | None = None,
    timeout: int = 240,
    reference: str | Path | None = None,
) -> ScoreBuildResult:
    """Score image -> Audiveris -> SongScore -> accompaniment -> MIDI (-> WAV)."""
    from backend.omr.recognition import RecognitionStatus, recognize_score

    recognition = recognize_score(image, work_dir=work_dir, timeout=timeout)
    if recognition.status is RecognitionStatus.FAILED or recognition.song_score is None:
        details = "; ".join(recognition.errors) or "no score was produced"
        raise ValueError(f"image recognition failed: {details}")

    recognized, repaired = _extend_incomplete_final_bar(recognition.song_score)
    score = build_score_from_musicxml(
        recognized,
        pattern=pattern,
        intro_bars=intro_bars,
        outro_bars=outro_bars,
        body_repeats=body_repeats,
        song_sections=song_sections,
        expression=expression,
        melody_mode=melody_mode,
        emotion=emotion,
        tempo=tempo,
    )
    quality_payload: dict[str, object] | None = None
    if reference is not None:
        from backend.omr.quality import compare_with_reference

        quality = compare_with_reference(reference, recognized)
        quality_payload = quality.as_dict()
        score.metadata["recognition_quality"] = quality_payload
        score.metadata["reference_musicxml"] = str(Path(reference).resolve())

    from backend.evaluation.recognition_validator import assess_recognition

    recognition = replace(recognition, quality_report=quality_payload)
    assessment = assess_recognition(recognition)
    recognition = replace(
        recognition,
        quality_report=assessment.quality_report,
        manual_review_required=assessment.manual_review_required,
        grade=assessment.grade,
    )
    score.metadata["final_bar_repaired"] = repaired
    score.metadata["source_image"] = str(recognition.source_path)
    score.metadata["recognition_status"] = recognition.status.value
    score.metadata["recognition_warnings"] = list(recognition.warnings)
    score.metadata["recognition"] = recognition.as_dict()
    score.metadata["recognition_result"] = recognition
    score.metadata["recognition_grade"] = assessment.grade
    score.metadata["recognition_checks"] = [check.as_dict() for check in assessment.checks]

    midi_path = Path(midi_dir) / f"{score.song_id}.mid"
    write_midi(score, midi_path)

    wav_path: Path | None = None
    if render:
        wav_path = Path(wav_dir) / f"{score.song_id}.wav"
        result: RenderResult = render_midi_to_wav(
            midi_path,
            wav_path,
            soundfont=soundfont,
            sample_rate=sample_rate,
            gain=gain,
            normalize=normalize,
            trim_to_seconds=score.duration_seconds if trim_tail else None,
        )
        verify_expected_duration(result.info, score.duration_seconds, tolerance=1.0)

    return ScoreBuildResult(
        score=score,
        midi_path=str(midi_path),
        wav_path=str(wav_path) if wav_path else None,
    )


def generate_from_jianpu(
    image: str | Path,
    *,
    pattern: str = "arpeggio",
    intro_bars: int = 4,
    outro_bars: int = 4,
    render: bool = True,
    midi_dir: str | Path = DEFAULT_MIDI_DIR,
    wav_dir: str | Path = DEFAULT_AUDIO_DIR,
    soundfont: str | None = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    gain: float = DEFAULT_GAIN,
    normalize: bool = True,
    trim_tail: bool = False,
    base_octave: int = 3,
    key: str | None = None,
    tempo: float | None = None,
    body_repeats: int = 2,
    song_sections: bool = True,
    expression: bool = True,
    melody_mode: str = "throughout",
    emotion: str = "neutral",
    motif_sections: bool = False,
    global_density: bool = False,
    interlude_bars: int = 0,
) -> ScoreBuildResult:
    """Jianpu image -> SongScore -> accompaniment -> MIDI (-> WAV)."""
    from backend.omr.jianpu_recognition import JianpuRecognitionError, recognize_jianpu

    try:
        recognition = recognize_jianpu(
            image,
            base_octave=base_octave,
            key=key,
            tempo=tempo,
        )
    except JianpuRecognitionError as exc:
        raise ValueError(f"jianpu recognition failed: {exc}") from exc
    if recognition.song_score is None:
        details = "; ".join(recognition.errors) or "no score was produced"
        raise ValueError(f"jianpu recognition failed: {details}")

    recognized, repaired = _extend_incomplete_final_bar(recognition.song_score)
    analysis: ChordAnalysis | None = None
    grid = recognized.metadata.get("chord_grid") or []
    if grid:
        analysis = ChordAnalysis(
            key_signature=recognized.key,
            tonal_center=recognized.tonal_center or recognized.key,
            events=tuple(
                ChordEvent(
                    root_pc=int(item["root_pc"]),
                    quality=str(item["quality"]),
                    start_beat=float(item["start_beat"]),
                    duration=float(item["duration"]),
                    bass_pc=None
                    if item.get("bass_pc") is None
                    else int(item["bass_pc"]),
                    inversion=int(item.get("inversion", 0)),
                    symbol=str(item.get("symbol", "")),
                    confidence=item.get("confidence"),
                    source=ChordSource(str(item.get("source", "printed"))),
                )
                for item in grid
            ),
            warnings=tuple(
                str(item) for item in recognized.metadata.get("chord_warnings", [])
            ),
        )
    elif recognized.chords:
        analysis = ChordAnalysis(
            key_signature=recognized.key,
            tonal_center=recognized.tonal_center or recognized.key,
            events=tuple(
                ChordEvent(
                    root_pc=chord.root_pc,
                    quality=chord.quality,
                    start_beat=chord.start_beat,
                    duration=chord.duration,
                    bass_pc=chord.bass_pc,
                    symbol=chord.symbol,
                    source=ChordSource.PRINTED,
                )
                for chord in recognized.chords
            ),
        )
    if analysis is None:
        analysis = analyze_chords(recognized)
    score = build_score_from_analysis(
        recognized,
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
    )
    score.metadata["final_bar_repaired"] = repaired
    score.metadata["source_image"] = str(recognition.source_path)
    score.metadata["recognition_status"] = recognition.status.value
    score.metadata["recognition_warnings"] = list(recognition.warnings)
    score.metadata["recognition"] = recognition.as_dict()
    score.metadata["recognition_result"] = recognition

    midi_path = Path(midi_dir) / f"{score.song_id}.mid"
    write_midi(score, midi_path)

    wav_path: Path | None = None
    if render:
        wav_path = Path(wav_dir) / f"{score.song_id}.wav"
        result: RenderResult = render_midi_to_wav(
            midi_path,
            wav_path,
            soundfont=soundfont,
            sample_rate=sample_rate,
            gain=gain,
            normalize=normalize,
            trim_to_seconds=score.duration_seconds if trim_tail else None,
        )
        verify_expected_duration(result.info, score.duration_seconds, tolerance=1.0)

    return ScoreBuildResult(
        score=score,
        midi_path=str(midi_path),
        wav_path=str(wav_path) if wav_path else None,
    )


def _extend_incomplete_final_bar(score: SongScore) -> tuple[SongScore, bool]:
    """OMR often drops trailing rests; trust the time signature for the last bar."""
    if not score.measures:
        return score, False
    bar_beats = score.time_signature.bar_beats
    last = score.measures[-1]
    if last.duration >= bar_beats - EPS:
        return score, False
    repaired_last = replace(last, duration=bar_beats)
    measures = (*score.measures[:-1], repaired_last)
    repaired = replace(score, measures=measures)
    repaired.validate()
    return repaired, True


def summarize(score: SongScore) -> dict[str, Any]:
    """Compact, JSON-friendly description used by the CLI and tests."""
    notes = score.all_notes
    return {
        "song_id": score.song_id,
        "title": score.title,
        "key": score.key,
        "tempo": score.tempo,
        "time_signature": str(score.time_signature),
        "pattern": score.arrangement.pattern,
        "total_bars": score.total_bars,
        "total_beats": score.total_beats,
        "duration_seconds": round(score.duration_seconds, 3),
        "sections": [
            {"name": s.name, "start_bar": s.start_bar, "end_bar": s.end_bar}
            for s in score.sections
        ],
        "chords": [chord.symbol for chord in score.chords],
        "notes_per_track": {track.name: len(track.notes) for track in score.tracks},
        "pitch_range": {
            "min": min(note.pitch for note in notes),
            "max": max(note.pitch for note in notes),
        },
    }
