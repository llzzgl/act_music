"""Tests for the automated music quality evaluation package."""

from __future__ import annotations

import json
import wave
from dataclasses import replace
from pathlib import Path

import mido
import numpy as np
import pytest

from backend.evaluation import CheckStatus, evaluate_song, format_report
from backend.evaluation.audio_validator import validate_audio
from backend.evaluation.midi_validator import validate_midi
from backend.models.song_score import TempoMark
from backend.music.midi_generator import write_midi
from backend.music.pipeline import PocConfig, build_score


@pytest.fixture()
def clean_score():
    return build_score(PocConfig(pattern="arpeggio"))


@pytest.fixture()
def clean_midi(clean_score, work_dir: Path) -> Path:
    path = work_dir / "clean.mid"
    write_midi(clean_score, path)
    return path


def _write_wav(path: Path, samples: np.ndarray, sample_rate: int = 44100) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(np.asarray(samples, dtype=np.int16).tobytes())


def _tone(seconds: float, amplitude: float = 0.5) -> np.ndarray:
    samples = int(44100 * seconds)
    t = np.arange(samples) / 44100
    return (np.sin(2 * np.pi * 440 * t) * amplitude * 32767).astype(np.int16)


def test_clean_poc_report_passes(clean_score, clean_midi: Path) -> None:
    report = evaluate_song(clean_score, midi_path=str(clean_midi))

    assert len(report.sections) == 5
    assert report.totals["fail"] == 0
    assert report.manual_review_required is False
    assert report.structure.status is CheckStatus.PASS
    assert report.midi.status is CheckStatus.PASS
    assert report.harmony.status is CheckStatus.PASS
    assert report.arrangement.status is CheckStatus.PASS
    # No audio was rendered, so the section is explicitly skipped, not failed.
    assert report.audio.status is CheckStatus.SKIP
    assert report.audio_checks[0].name == "audio_skipped"


def test_report_is_json_serialisable(clean_score, clean_midi: Path) -> None:
    payload = evaluate_song(clean_score, midi_path=str(clean_midi)).as_dict()
    restored = json.loads(json.dumps(payload))

    assert restored["song_id"] == clean_score.song_id
    assert restored["summary"]["fail"] == 0
    assert set(restored) >= {
        "structure_checks",
        "midi_checks",
        "harmony_checks",
        "arrangement_checks",
        "audio_checks",
        "warnings",
        "manual_review_required",
    }


def test_broken_measure_timeline_fails(clean_score) -> None:
    shifted = replace(
        clean_score.measures[1],
        start_beat=clean_score.measures[1].start_beat + 1.0,
    )
    broken = replace(
        clean_score,
        measures=(clean_score.measures[0], shifted, *clean_score.measures[2:]),
    )

    report = evaluate_song(broken)

    assert report.structure.status is CheckStatus.FAIL
    assert any(check.name == "measure_timeline" for check in report.structure.failed)
    assert report.manual_review_required is True


def test_midi_note_pairing_detects_unmatched_note_on(clean_score, clean_midi: Path) -> None:
    midi = mido.MidiFile(str(clean_midi))
    removed = False
    for track in midi.tracks:
        for index, message in enumerate(track):
            if message.type == "note_off":
                del track[index]
                removed = True
                break
        if removed:
            break
    assert removed
    midi.save(str(clean_midi))

    checks = validate_midi(str(clean_midi), clean_score)

    pairing = next(check for check in checks if check.name == "note_pairing")
    assert pairing.status is CheckStatus.FAIL


def test_midi_tempo_events_detect_mismatch(clean_score, clean_midi: Path) -> None:
    faster = replace(
        clean_score,
        tempo=120.0,
        tempo_map=(TempoMark(beat=0.0, bpm=120.0),),
    )

    checks = validate_midi(str(clean_midi), faster)

    tempo = next(check for check in checks if check.name == "tempo_events")
    assert tempo.status is CheckStatus.FAIL


def test_wrong_chord_tones_are_a_warning(clean_score) -> None:
    chords = tuple(
        replace(chord, root_pc=(chord.root_pc + 1) % 12) for chord in clean_score.chords
    )
    mutated = replace(clean_score, chords=chords)

    report = evaluate_song(mutated)

    assert report.harmony.status is CheckStatus.WARN
    assert report.manual_review_required is True
    assert any("chord" in warning for warning in report.warnings)


def test_left_hand_pitch_outside_range_is_a_warning(clean_score) -> None:
    target = next(note for note in clean_score.notes if note.voice == 1)
    notes = tuple(
        replace(note, pitch=80) if note == target else note for note in clean_score.notes
    )
    tracks = tuple(
        replace(
            track,
            notes=tuple(replace(note, pitch=80) if note == target else note for note in track.notes),
        )
        for track in clean_score.tracks
    )
    mutated = replace(clean_score, notes=notes, tracks=tracks)

    report = evaluate_song(mutated)

    assert any(check.name == "hand_ranges" for check in report.arrangement.warned)
    assert report.manual_review_required is True


def test_audio_validator_accepts_a_clean_tone(work_dir: Path) -> None:
    path = work_dir / "tone.wav"
    _write_wav(path, _tone(1.0))

    checks = validate_audio(str(path), expected_seconds=1.0)

    assert not [check for check in checks if check.status is CheckStatus.FAIL]


def test_audio_validator_flags_clipping(work_dir: Path) -> None:
    path = work_dir / "clipped.wav"
    square = np.tile(np.array([32767, -32767], dtype=np.int16), 22050)
    _write_wav(path, square)

    checks = validate_audio(str(path), expected_seconds=1.0)

    clipping = next(check for check in checks if check.name == "clipping")
    assert clipping.status is CheckStatus.FAIL


def test_audio_validator_flags_short_and_silent_audio(work_dir: Path) -> None:
    short = work_dir / "short.wav"
    _write_wav(short, _tone(0.2))
    duration = next(
        check for check in validate_audio(str(short), expected_seconds=5.0) if check.name == "audio_duration"
    )

    silent = work_dir / "silent.wav"
    _write_wav(silent, np.zeros(44100, dtype=np.int16))
    level = next(
        check for check in validate_audio(str(silent), expected_seconds=1.0) if check.name == "signal_level"
    )

    assert duration.status is CheckStatus.FAIL
    assert level.status is CheckStatus.FAIL


def test_format_report_lists_warnings(clean_score) -> None:
    chords = tuple(
        replace(chord, root_pc=(chord.root_pc + 1) % 12) for chord in clean_score.chords
    )
    report = evaluate_song(replace(clean_score, chords=chords))

    text = format_report(report)

    assert "warning" in text
    assert "manual review: recommended" in text


def _recognition(
    score,
    *,
    status: str = "ok",
    quality: dict | None = None,
    warnings: tuple[str, ...] = (),
):
    from types import SimpleNamespace

    return SimpleNamespace(
        status=SimpleNamespace(value=status),
        song_score=score,
        warnings=warnings,
        errors=(),
        quality_report=quality,
    )


def _quality(matched: int, reference: int = 8) -> dict:
    ratio = matched / reference
    return {
        "reference_notes": reference,
        "recognized_notes": reference,
        "matched": matched,
        "note_recall": ratio,
        "onset_accuracy": ratio,
        "duration_accuracy": ratio,
        "key_match": True,
        "time_signature_match": True,
        "key_reference": "0:major",
        "key_recognized": "0:major",
    }


def test_recognition_with_missing_notes_requires_manual_review(clean_score) -> None:
    from backend.evaluation.recognition_validator import assess_recognition

    assessment = assess_recognition(_recognition(clean_score, quality=_quality(7)))

    assert assessment.grade == "B"
    assert assessment.manual_review_required is True
    recall = next(check for check in assessment.checks if check.name == "note_recall")
    assert recall.status is CheckStatus.WARN
    assert "0.875" in recall.message


def test_recognition_with_severe_note_loss_fails(clean_score) -> None:
    from backend.evaluation.recognition_validator import assess_recognition

    assessment = assess_recognition(_recognition(clean_score, quality=_quality(4)))

    assert assessment.grade == "C"
    assert assessment.manual_review_required is True
    assert any(check.status is CheckStatus.FAIL for check in assessment.checks)


def test_recognition_failure_is_grade_d(clean_score) -> None:
    from types import SimpleNamespace

    from backend.evaluation.recognition_validator import assess_recognition

    result = SimpleNamespace(
        status=SimpleNamespace(value="failed"),
        song_score=None,
        warnings=(),
        errors=("OMR failed",),
        quality_report=None,
    )

    assessment = assess_recognition(result)

    assert assessment.grade == "D"
    assert assessment.manual_review_required is True


def test_missing_staff_is_flagged(clean_score) -> None:
    from types import SimpleNamespace

    from backend.evaluation.recognition_validator import assess_recognition

    fake_score = SimpleNamespace(
        all_notes=[SimpleNamespace(part_id="P1", staff_id=1)],
        parts=[SimpleNamespace(part_id="P1", staff_ids=(1, 2))],
        validate=lambda: None,
    )

    assessment = assess_recognition(_recognition(fake_score, status="ok"))

    coverage = next(check for check in assessment.checks if check.name == "part_coverage")
    assert coverage.status is CheckStatus.WARN
    assert coverage.metrics["missing_staves"] == [2]
    assert assessment.grade == "B"


def test_evaluate_song_adds_recognition_section(clean_score) -> None:
    report = evaluate_song(clean_score, recognition=_recognition(clean_score, quality=_quality(7)))

    assert len(report.sections) == 6
    assert report.recognition is not None
    assert report.recognition_grade == "B"
    assert report.manual_review_required is True
    payload = report.as_dict()
    assert payload["recognition_grade"] == "B"
    assert payload["recognition_checks"]["status"] == "warn"


def test_clean_recognition_is_grade_a(clean_score) -> None:
    report = evaluate_song(clean_score, recognition=_recognition(clean_score))

    assert report.recognition_grade == "A"
    assert report.manual_review_required is False
