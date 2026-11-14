"""Rule-based intro / outro generation.

The section harmony is derived from the song's key instead of copied from the
body progression, so a different song key produces a different intro. The intro
is a IV–V–I–V turnaround in the song key (ending on the dominant so it resolves
into the first body chord); the outro is a plagal IV–V–I cadence whose final bar
is sustained by the arranger.
"""

from __future__ import annotations

from collections.abc import Sequence

from backend.models.song_score import Chord
from backend.music.theory import ChordSpec, diatonic_chord

#: Scale degrees used for a four-bar intro in a major key.
INTRO_DEGREES: tuple[int, ...] = (4, 5, 1, 5)
#: Scale degrees used for a four-bar outro in a major key.
OUTRO_DEGREES: tuple[int, ...] = (4, 5, 1, 1)

INTRO_FINAL_DEGREE = 5
OUTRO_FINAL_DEGREE = 1


def _degrees_for_bars(degrees: Sequence[int], bars: int, final_degree: int) -> list[int]:
    if not degrees:
        raise ValueError("degrees must contain at least one scale degree")
    for degree in (*degrees, final_degree):
        if not 1 <= degree <= 7:
            raise ValueError(f"scale degree must be 1..7, got {degree}")
    if bars < 0:
        raise ValueError(f"bar count must be >= 0, got {bars}")
    if bars == 0:
        return []
    chosen = [degrees[index % len(degrees)] for index in range(bars)]
    chosen[-1] = final_degree
    return chosen


def build_chords(
    key_pc: int,
    degrees: Sequence[int],
    *,
    bars: int,
    bar_beats: float,
    start_beat: float,
    final_degree: int,
    mode: str = "major",
) -> list[Chord]:
    """Turn scale degrees into absolute-beat :class:`Chord` objects."""
    if bar_beats <= 0:
        raise ValueError(f"bar_beats must be > 0, got {bar_beats}")
    if start_beat < 0:
        raise ValueError(f"start_beat must be >= 0, got {start_beat}")

    chosen = _degrees_for_bars(degrees, bars, final_degree)
    chords: list[Chord] = []
    for index, degree in enumerate(chosen):
        spec: ChordSpec = diatonic_chord(key_pc, degree, mode=mode)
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


def build_intro(
    key_pc: int,
    *,
    bars: int = 4,
    bar_beats: float = 4.0,
    start_beat: float = 0.0,
    mode: str = "major",
) -> list[Chord]:
    """Four bars that set the key and lead into the body with a dominant."""
    return build_chords(
        key_pc,
        INTRO_DEGREES,
        bars=bars,
        bar_beats=bar_beats,
        start_beat=start_beat,
        final_degree=INTRO_FINAL_DEGREE,
        mode=mode,
    )


def build_outro(
    key_pc: int,
    *,
    bars: int = 4,
    bar_beats: float = 4.0,
    start_beat: float = 0.0,
    mode: str = "major",
) -> list[Chord]:
    """Four bars that cadence on the tonic and set up the sustained ending."""
    return build_chords(
        key_pc,
        OUTRO_DEGREES,
        bars=bars,
        bar_beats=bar_beats,
        start_beat=start_beat,
        final_degree=OUTRO_FINAL_DEGREE,
        mode=mode,
    )
