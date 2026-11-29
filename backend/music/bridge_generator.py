"""Transition Arrangement / Bridge Generator (P1).

Generates piano-only harmonic bridges between a source phrase release and a
target segment entry without inserting conflicting full melodies or truncating
bars mid-measure.  Reuses existing score interlude material when available.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.models.song_score import (
    EPS,
    VOICE_LEFT,
    VOICE_RIGHT,
    ArrangementConfig,
    Chord,
    ControlChange,
    Hand,
    KeySignatureEvent,
    Measure,
    MusicNote,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    TimeSignatureEvent,
    Track,
    with_measure_notes,
)
from backend.models.transition import BridgeLengthChoice, BridgePlan, TargetEntry
from backend.music.theory import (
    CHORD_INTERVALS,
    chord_symbol,
    key_fifths,
    midi_pitch,
    parse_chord,
    parse_key_name,
)


@dataclass(frozen=True)
class GeneratedBridge:
    plan: BridgePlan
    score: SongScore


def _clamp_vel(value: float) -> int:
    return max(28, min(92, round(value)))


def _choose_progression(
    source_chord_sym: str,
    target_chord_sym: str,
    cadence_type: str,
    target_key: str,
    bars: int,
) -> tuple[str, ...]:
    tonic_pc, mode = parse_key_name(target_key)
    dom_sym = chord_symbol((tonic_pc + 7) % 12, "dom7")
    sub_pc = (tonic_pc + 5) % 12
    sub_sym = chord_symbol(sub_pc, "min" if mode == "minor" else "maj")
    supertonic_pc = (tonic_pc + 2) % 12
    supertonic_sym = chord_symbol(supertonic_pc, "m7b5" if mode == "minor" else "min7")
    tonic_sym = chord_symbol(tonic_pc, "min" if mode == "minor" else "maj")

    if bars == 1:
        return (dom_sym if target_chord_sym == tonic_sym else target_chord_sym,)
    if bars == 2:
        first = sub_sym if cadence_type in ("HC", "deceptive") else (source_chord_sym or tonic_sym)
        return (first, dom_sym)
    # 4 bars: smooth pre-dominant -> dominant setup into target
    return (source_chord_sym or tonic_sym, supertonic_sym, sub_sym, dom_sym)


def _voice_chord_rh(chord: Chord, prev_top: int | None) -> list[int]:
    """Smooth voice-leading for right-hand piano accompaniment (below vocal peak)."""
    intervals = CHORD_INTERVALS[chord.quality]
    base = [midi_pitch((chord.root_pc + iv) % 12, 4) for iv in intervals[:3]]
    candidates: list[list[int]] = []
    for shift in (-12, 0, 12):
        voiced = sorted(p + shift for p in base if 52 <= p + shift <= 76)
        if voiced:
            candidates.append(voiced)
    if not candidates:
        candidates = [[midi_pitch(chord.root_pc, 4)]]
    if prev_top is None:
        return candidates[0]
    return min(candidates, key=lambda pitches: abs(pitches[-1] - prev_top))


def generate_bridge(
    score: SongScore,
    *,
    bridge_plan_id: str,
    source_beat: float,
    target_entry: TargetEntry,
    cadence_type: str = "PAC",
    length_choice: BridgeLengthChoice = "auto",
) -> GeneratedBridge:
    """Build a standalone playable ``SongScore`` for a 1/2/4-bar piano bridge."""
    if length_choice == "direct":
        raise ValueError("direct segue does not require a bridge")
    if length_choice == "auto":
        bars = 2 if cadence_type in ("PAC", "IAC", "lyric_sentence") else 1
    else:
        bars = int(length_choice)
    if bars not in (1, 2, 4):
        raise ValueError(f"bridge bars must be 1, 2, or 4, got {bars}")

    source_chord = next(
        (c for c in score.chords if c.start_beat - EPS <= source_beat < c.end_beat - EPS),
        score.chords[-1] if score.chords else None,
    )
    target_chord = next(
        (
            c
            for c in score.chords
            if c.start_beat - EPS <= target_entry.bar_start_beat < c.end_beat - EPS
        ),
        score.chords[0] if score.chords else None,
    )
    source_sym = source_chord.symbol if source_chord else score.key.split()[0]
    target_sym = target_chord.symbol if target_chord else score.key.split()[0]

    # Check if the score already has a matching interlude section to reuse
    reused_existing = False
    existing_interlude = next((s for s in score.sections if s.name == "interlude"), None)
    if existing_interlude is not None and (existing_interlude.end_bar - existing_interlude.start_bar + 1) == bars:
        reused_existing = True

    progression = _choose_progression(source_sym, target_sym, cadence_type, score.key, bars)
    ts_parts = target_entry.time_signature.split("/")
    ts = (
        TimeSignature(int(ts_parts[0]), int(ts_parts[1]))
        if len(ts_parts) == 2
        else score.time_signature
    )
    bar_beats = ts.bar_beats
    tempo_bpm = score.tempo_map[0].bpm if score.tempo_map else score.tempo

    measures: list[Measure] = []
    chords: list[Chord] = []
    notes: list[MusicNote] = []
    pedal: list[ControlChange] = []
    prev_top: int | None = None

    for bar_idx in range(bars):
        bar_start = bar_idx * bar_beats
        sym = progression[bar_idx % len(progression)]
        spec = parse_chord(sym)
        chord = Chord(
            symbol=spec.symbol,
            root_pc=spec.root_pc,
            quality=spec.quality,
            start_beat=bar_start,
            duration=bar_beats,
        )
        chords.append(chord)
        measures.append(
            Measure(
                measure_number=bar_idx + 1,
                start_beat=bar_start,
                duration=bar_beats,
                time_signature=ts,
            )
        )
        # On the final bridge bar, leave breathing room if target enters with pickup
        active_span = bar_beats
        if bar_idx == bars - 1 and target_entry.pickup_offset_beats > EPS:
            active_span = max(1.0, bar_beats - 0.5)

        bass_pc = chord.bass_pc if chord.bass_pc is not None else spec.root_pc
        bass_pitch = midi_pitch(bass_pc, 2)
        notes.append(
            MusicNote(
                pitch=bass_pitch,
                start_beat=bar_start,
                duration=max(0.5, active_span - 0.1),
                velocity=_clamp_vel(62),
                voice=VOICE_LEFT,
                role="interlude",
                source="bridge",
            )
        )

        rh_pitches = _voice_chord_rh(chord, prev_top)
        prev_top = rh_pitches[-1]
        steps = max(2, min(4, int(active_span)))
        slot = active_span / steps
        for step in range(steps):
            pitch = rh_pitches[step % len(rh_pitches)]
            notes.append(
                MusicNote(
                    pitch=pitch,
                    start_beat=bar_start + step * slot,
                    duration=max(0.25, slot * 0.85),
                    velocity=_clamp_vel(60 + (4 if step == 0 else -3)),
                    voice=VOICE_RIGHT,
                    role="interlude",
                    source="bridge",
                )
            )
        pedal.append(ControlChange(beat=bar_start, controller=64, value=127))
        pedal.append(ControlChange(beat=bar_start + active_span - 0.05, controller=64, value=0))

    total_beats = bars * bar_beats
    tonic_pc, mode = parse_key_name(score.key)
    bridge_measures = with_measure_notes(measures, notes)
    rh_notes = tuple(sorted((n for n in notes if n.voice == VOICE_RIGHT), key=lambda n: (n.start_beat, n.pitch)))
    lh_notes = tuple(sorted((n for n in notes if n.voice == VOICE_LEFT), key=lambda n: (n.start_beat, n.pitch)))

    bridge_score = SongScore(
        song_id=f"{score.song_id}-{bridge_plan_id}",
        title=f"{score.title} (Bridge {bars} bars)",
        key=score.key,
        tempo=tempo_bpm,
        time_signature=ts,
        tempo_map=(TempoMark(beat=0.0, bpm=tempo_bpm),),
        measures=bridge_measures,
        sections=(Section(name="interlude", start_bar=1, end_bar=bars),),
        chords=tuple(chords),
        tracks=(
            Track(index=0, name="right_hand", program=0, hand=Hand.RIGHT, notes=rh_notes),
            Track(
                index=1,
                name="left_hand",
                program=0,
                hand=Hand.LEFT,
                notes=lh_notes,
                control_changes=tuple(pedal),
            ),
        ),
        arrangement=ArrangementConfig(
            pattern="block",
            intro_bars=0,
            body_bars=bars,
            interlude_bars=0,
            outro_bars=0,
        ),
        notes=tuple(sorted(notes, key=lambda n: (n.start_beat, n.pitch))),
        key_signature_events=(
            KeySignatureEvent(
                beat=0.0,
                tonic=tonic_pc,
                mode=mode,
                fifths=key_fifths(tonic_pc, mode),
            ),
        ),
        time_signature_events=(TimeSignatureEvent(beat=0.0, time_signature=ts),),
    )
    bridge_score.validate()

    plan = BridgePlan(
        bridge_plan_id=bridge_plan_id,
        bars=bars,
        duration_beats=round(total_beats, 4),
        source_chord=source_sym,
        cadence_type=cadence_type,
        target_chord=target_sym,
        target_key=score.key,
        target_pickup_beats=target_entry.pickup_offset_beats,
        chord_progression=progression,
        style="piano_bridge",
        reused_existing=reused_existing,
        fallback_used=False,
        reason=f"生成 {bars} 小节钢琴过渡和声（{' -> '.join(progression)}）衔接目标 {target_sym}",
    )
    return GeneratedBridge(plan=plan, score=bridge_score)
