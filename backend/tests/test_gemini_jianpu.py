"""Tests for Google AI Studio Gemini Vision Jianpu OMR integration."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.config.env import (
    get_gemini_api_key,
    get_gemini_omr_model,
    is_gemini_omr_enabled,
    load_project_env,
)
from backend.omr.gemini_jianpu import (
    build_score_from_gemini_payload,
    recognize_jianpu_with_gemini,
    unroll_repeat_bars,
)
from backend.services.recognition_service import _recognize_jianpu_best


def test_load_project_env_reads_key_without_overwriting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nGEMINI_API_KEY='test-key-123'\nGEMINI_OMR_MODEL=gemini-2.5-pro\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_OMR_MODEL", raising=False)
    monkeypatch.setattr("backend.config.env.PROJECT_ROOT", tmp_path)

    loaded = load_project_env()
    assert loaded == env_file
    assert get_gemini_api_key() == "test-key-123"
    assert get_gemini_omr_model() == "gemini-2.5-pro"
    assert is_gemini_omr_enabled() is True
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_OMR_MODEL", raising=False)


def test_unroll_repeat_bars_handles_volta_and_dc() -> None:
    bars = [
        {"bar_number": 1, "section": "Intro"},
        {"bar_number": 2, "section": "Verse", "repeat_start": True},
        {"bar_number": 3, "volta": 1, "repeat_end": True},
        {"bar_number": 4, "volta": 2},
        {"bar_number": 5, "section": "Chorus", "nav_marker": "To Coda"},
        {"bar_number": 6, "nav_marker": "D.C. al Coda"},
        {"bar_number": 7, "nav_marker": "Coda"},
    ]
    assert unroll_repeat_bars(bars) == [1, 2, 3, 2, 4, 5, 6, 2, 4, 5, 7]


def test_build_score_from_gemini_payload_merges_ties_and_preserves_sixteenths() -> None:
    payload = {
        "title": "测试曲",
        "key": "A major",
        "time_signature": "4/4",
        "tempo": 66,
        "bars": [
            {
                "bar_number": 1,
                "section": "Verse",
                "chords": [{"symbol": "A", "beat_offset": 0.0}],
                "notes": [
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 4, "octave": 0, "duration": 0.5, "tied_to_next": False},
                ],
            },
            {
                "bar_number": 2,
                "repeat_start": True,
                "chords": [
                    {"symbol": "A", "beat_offset": 0.0},
                    {"symbol": "E/G#", "beat_offset": 2.0},
                ],
                "lyrics": "献上生命",
                "notes": [
                    {"degree": 3, "octave": 0, "duration": 0.25, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 0.25, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 1, "octave": 1, "duration": 3.0, "tied_to_next": True},
                ],
            },
            {
                "bar_number": 3,
                "chords": [{"symbol": "F#m", "beat_offset": 0.0}],
                "notes": [
                    {"degree": 1, "octave": 1, "duration": 4.0, "tied_to_next": False},
                ],
            },
        ],
    }

    res = build_score_from_gemini_payload(payload)
    score = res.song_score
    assert score.title == "测试曲"
    assert score.key == "A major"
    assert score.tempo == 66.0
    assert len(score.measures) == 3
    assert score.metadata["pickup_bars"] == [{"bar": 1, "beats": 1.0}]
    # Note from bar 2 (3 beats) + bar 3 (4 beats) merged across barline -> 7.0 beats
    assert score.notes[-1].duration == pytest.approx(7.0)
    assert score.notes[2].duration == pytest.approx(0.25)
    assert [c.symbol for c in score.chords] == ["A", "A", "E/G#", "F#m"]
    assert score.metadata["lyrics"] == [{"bar": 2, "text": "献上生命", "confidence": 0.99, "line": 0}]
    assert score.metadata["segments"][0]["name"] == "Verse"
    assert score.metadata["segments"][0]["start_offset_beats"] == pytest.approx(0.0)


def test_recognize_jianpu_with_gemini_mocked_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_OMR_MODEL", raising=False)
    img = tmp_path / "score.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0test")

    mock_payload = {
        "title": "Demo",
        "key": "C major",
        "time_signature": "4/4",
        "tempo": 80,
        "bars": [
            {
                "bar_number": 1,
                "notes": [
                    {"degree": 1, "octave": 0, "duration": 1.0, "tied_to_next": False},
                    {"degree": 2, "octave": 0, "duration": 1.0, "tied_to_next": False},
                    {"degree": 3, "octave": 0, "duration": 2.0, "tied_to_next": False},
                ],
            }
        ],
    }

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(mock_payload)}]}}
                ]
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            assert "gemini-2.5-flash:generateContent" in url
            assert headers["x-goog-api-key"] == "ai-studio-key"
            return _FakeResp()

    monkeypatch.setattr("backend.omr.gemini_jianpu.httpx.Client", _FakeClient)
    res = recognize_jianpu_with_gemini(img, api_key="ai-studio-key")
    assert res.engine == "gemini_jianpu"
    assert len(res.song_score.notes) == 3


def test_recognition_service_falls_back_to_local_on_gemini_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import dataclass

    @dataclass
    class _FakeResult:
        song_score: object
        warnings: tuple[str, ...]

    monkeypatch.setattr("backend.services.recognition_service.is_dolce_omr_available", lambda: False)
    monkeypatch.setattr("backend.services.recognition_service.is_gemini_omr_enabled", lambda: True)
    monkeypatch.setattr(
        "backend.services.recognition_service.recognize_jianpu_with_gemini",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("429 Too Many Requests")),
    )
    fake_local = _FakeResult(song_score=object(), warnings=("local ok",))
    monkeypatch.setattr(
        "backend.services.recognition_service.recognize_jianpu",
        lambda *a, **kw: fake_local,
    )
    res = _recognize_jianpu_best("dummy.jpg", work_dir="/tmp")
    assert "429 Too Many Requests" in res.warnings[0]
    assert "local ok" in res.warnings


def test_recognize_jianpu_with_gemini_falls_back_to_backup_model_on_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_OMR_MODEL", raising=False)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    img = tmp_path / "score.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0test")

    mock_payload = {
        "title": "FallbackDemo",
        "key": "C major",
        "time_signature": "4/4",
        "tempo": 80,
        "bars": [
            {
                "bar_number": 1,
                "notes": [
                    {"degree": 1, "octave": 0, "duration": 2.0, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 2.0, "tied_to_next": False},
                ],
            }
        ],
    }

    calls: list[str] = []

    class _Resp:
        def __init__(self, code: int, data=None, text: str = ""):
            self.status_code = code
            self._data = data
            self.text = text

        def json(self):
            return self._data

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            calls.append(url)
            if "gemini-2.5-flash:" in url:
                return _Resp(503, text="high demand")
            if "gemini-2.5-pro:" in url:
                return _Resp(404, text="unavailable")
            return _Resp(
                200,
                data={
                    "candidates": [
                        {"content": {"parts": [{"text": json_lib.dumps(mock_payload)}]}}
                    ]
                },
            )

    import json as json_lib

    monkeypatch.setattr("backend.omr.gemini_jianpu.httpx.Client", _FakeClient)
    res = recognize_jianpu_with_gemini(img, api_key="ai-studio-key")
    assert res.engine_version == "gemini-3.5-flash-lite"
    assert len(calls) == 4


def test_build_image_parts_adds_zoom_crops_for_tall_scores(tmp_path: Path) -> None:
    from PIL import Image
    from backend.omr.gemini_jianpu import _build_image_parts

    img_path = tmp_path / "tall.jpg"
    Image.new("RGB", (800, 1200), color="white").save(img_path, format="JPEG")
    parts, has_crops = _build_image_parts(img_path, "image/jpeg")
    assert has_crops is True
    assert len(parts) == 5


def test_recognize_jianpu_with_gemini_repairs_swallowed_pickup_bar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    monkeypatch.delenv("GEMINI_OMR_MODEL", raising=False)
    img_path = tmp_path / "score_tall.jpg"
    Image.new("RGB", (800, 1200), color="white").save(img_path, format="JPEG")

    stage1_payload = {
        "title": "RepairDemo",
        "key": "A major",
        "time_signature": "4/4",
        "tempo": 66,
        "bars": [
            {
                "bar_number": 1,
                "repeat_start": True,
                "section": "Verse",
                "notes": [
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 4, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 4, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 2, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 2, "octave": 0, "duration": 0.5, "tied_to_next": False},
                ],
            }
        ],
    }

    repair_payload = {
        "replacements": [
            {
                "target_bar_number": 1,
                "bars": [
                    {
                        "bar_number": 1,
                        "section": "Verse",
                        "notes": [
                            {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 4, "octave": 0, "duration": 0.5, "tied_to_next": False},
                        ],
                    },
                    {
                        "bar_number": 2,
                        "repeat_start": True,
                        "notes": [
                            {"degree": 4, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 2, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 3, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                            {"degree": 2, "octave": 0, "duration": 0.5, "tied_to_next": False},
                        ],
                    },
                ],
            }
        ]
    }

    call_count = 0

    class _Resp:
        status_code = 200
        text = ""

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return {
                "candidates": [
                    {"content": {"parts": [{"text": json.dumps(self._payload)}]}}
                ]
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            nonlocal call_count
            call_count += 1
            return _Resp(stage1_payload if call_count == 1 else repair_payload)

    monkeypatch.setattr("backend.omr.gemini_jianpu.httpx.Client", _FakeClient)
    res = recognize_jianpu_with_gemini(img_path, api_key="ai-studio-key")
    assert call_count == 2
    assert len(res.song_score.measures) == 2
    assert res.song_score.measures[0].duration == pytest.approx(1.0)
    assert res.song_score.measures[1].duration == pytest.approx(4.0)


def test_build_score_merges_intra_bar_short_arc_tie() -> None:
    payload = {
        "title": "IntraTie",
        "key": "A major",
        "time_signature": "4/4",
        "tempo": 66,
        "bars": [
            {
                "bar_number": 1,
                "notes": [
                    {"degree": 7, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 6, "octave": 0, "duration": 0.5, "tied_to_next": True},
                    {"degree": 6, "octave": 0, "duration": 2.0, "tied_to_next": False},
                    {"degree": 2, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 6, "octave": 0, "duration": 0.5, "tied_to_next": False},
                ],
            }
        ],
    }
    res = build_score_from_gemini_payload(payload)
    notes = res.song_score.notes
    assert len(notes) == 4
    assert notes[1].duration == pytest.approx(2.5)
    assert res.song_score.metadata["tied_notes"] == 1


def test_build_score_from_gemini_payload_multiverse_6_8_and_bb_key() -> None:
    payload = {
        "title": "平安夜",
        "key": "Bb major",
        "time_signature": "6/8",
        "tempo": 72,
        "bars": [
            {
                "bar_number": 1,
                "chords": [{"symbol": "Bb", "beat_offset": 0.0}],
                "lyrics": ["平安夜，", "平安夜，", "平安夜，"],
                "notes": [
                    {"degree": 5, "octave": 0, "duration": 0.75, "tied_to_next": False},
                    {"degree": 6, "octave": 0, "duration": 0.25, "tied_to_next": False},
                    {"degree": 5, "octave": 0, "duration": 0.5, "tied_to_next": False},
                    {"degree": 3, "octave": 0, "duration": 1.5, "tied_to_next": False},
                ],
            },
            {
                "bar_number": 2,
                "chords": [{"symbol": "Eb", "beat_offset": 0.0}],
                "lyrics": ["万暗中，", "牧羊人，", "神子爱，"],
                "notes": [
                    {"degree": 2, "octave": 1, "duration": 1.0, "tied_to_next": False},
                    {"degree": 2, "octave": 1, "duration": 0.5, "tied_to_next": False},
                    {"degree": 7, "octave": 0, "duration": 1.5, "tied_to_next": False},
                ],
            },
        ],
    }

    res = build_score_from_gemini_payload(payload)
    sc = res.song_score
    assert sc.key == "Bb major"
    assert str(sc.time_signature) == "6/8"
    assert sc.metadata["lyrics"] == [
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 0},
        {"bar": 2, "text": "万暗中，", "confidence": 0.99, "line": 0},
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 1},
        {"bar": 2, "text": "牧羊人，", "confidence": 0.99, "line": 1},
        {"bar": 1, "text": "平安夜，", "confidence": 0.99, "line": 2},
        {"bar": 2, "text": "神子爱，", "confidence": 0.99, "line": 2},
    ]


