"""End-to-end PoC pipeline: config -> SongScore -> MIDI -> WAV.

One call to :func:`generate` performs every step required by phase 1, which is
what the CLI exposes as a single command.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.audio.audio_renderer import (
    DEFAULT_GAIN,
    DEFAULT_SAMPLE_RATE,
    RenderResult,
    render_midi_to_wav,
    verify_expected_duration,
)
from backend.models.song_score import (
    ArrangementConfig,
    Chord,
    Hand,
    MusicNote,
    ScoreBuildResult,
    Section,
    SongScore,
    TempoMark,
    TimeSignature,
    Track,
    notes_by_measure,
    parse_progression,
)
from backend.music.midi_generator import write_midi
from backend.music.piano_arranger import arrange_progression, split_by_hand
from backend.music.section_generator import build_intro, build_outro
from backend.music.theory import key_pitch_class, parse_chord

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
    time_signature: TimeSignature = TimeSignature(4, 4)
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
    soundfont: str | None = None

    def __post_init__(self) -> None:
        if self.tempo <= 0:
            raise ValueError(f"tempo must be > 0, got {self.tempo}")
        if self.intro_bars + self.body_bars + self.outro_bars == 0:
            raise ValueError("the song must contain at least one bar")
        if self.body_bars > 0 and not self.progression:
            raise ValueError("a non-empty progression is required for the body")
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
    for segment in segments:
        chords.extend(segment.chords)
        notes.extend(
            arrange_progression(
                segment.chords,
                arrangement,
                velocity_scale=segment.velocity_scale,
                final_chord=segment.final,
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


def _track(index: int, hand: Hand, program: int, notes: list[MusicNote]) -> Track:
    ordered = tuple(sorted(notes, key=lambda note: (note.start_beat, note.pitch)))
    return Track(index=index, name=f"{hand.value}_hand", program=program, hand=hand, notes=ordered)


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
        )
        verify_expected_duration(result.info, score.duration_seconds, tolerance=1.0)

    return ScoreBuildResult(score=score, midi_path=str(midi_path), wav_path=str(wav_path) if wav_path else None)


def summarize(score: SongScore) -> dict[str, Any]:
    """Compact, JSON-friendly description used by the CLI and tests."""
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
            "min": min(note.pitch for note in score.notes),
            "max": max(note.pitch for note in score.notes),
        },
    }
