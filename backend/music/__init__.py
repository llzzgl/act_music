"""Rule-based music engine: theory, arranging, sections, MIDI and the PoC pipeline."""

from .midi_generator import inspect_midi, write_midi
from .piano_arranger import (
    PATTERNS,
    arrange_chord,
    arrange_final_chord,
    arrange_progression,
    split_by_hand,
)
from .pipeline import PocConfig, build_score, generate, summarize
from .section_generator import build_intro, build_outro
from .theory import (
    CHORD_INTERVALS,
    ChordSpec,
    chord_pitches,
    chord_symbol,
    diatonic_chord,
    key_pitch_class,
    major_scale,
    midi_pitch,
    parse_chord,
)

__all__ = [
    "CHORD_INTERVALS",
    "PATTERNS",
    "ChordSpec",
    "PocConfig",
    "arrange_chord",
    "arrange_final_chord",
    "arrange_progression",
    "build_intro",
    "build_outro",
    "build_score",
    "chord_pitches",
    "chord_symbol",
    "diatonic_chord",
    "generate",
    "inspect_midi",
    "key_pitch_class",
    "major_scale",
    "midi_pitch",
    "parse_chord",
    "split_by_hand",
    "summarize",
    "write_midi",
]
