"""Request/response models for the workbench API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SongCreate(BaseModel):
    title: str = Field(default="", max_length=200)


class SongUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SongBatchRequest(BaseModel):
    action: Literal["delete", "rename"]
    song_ids: list[str] = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)


class SongBatchResponse(BaseModel):
    action: str
    affected_count: int
    song_ids: list[str] = Field(default_factory=list)
    missing_ids: list[str] = Field(default_factory=list)


class RevisionSummary(BaseModel):
    id: str
    revision_no: int
    source: str
    is_current: bool
    note_count: int
    measure_count: int
    key_label: str
    created_at: str
    parent_revision_id: str | None = None


class SongOut(BaseModel):
    id: str
    title: str
    status: str
    latest_recognition_run_id: str | None = None
    latest_score_revision_id: str | None = None
    created_at: str
    updated_at: str
    note_count: int = 0
    measure_count: int = 0
    key_label: str = ""
    engine: str = ""
    arrangement_count: int = 0
    has_ready_arrangement: bool = False
    latest_arrangement_id: str | None = None


class SongDetail(SongOut):
    current_revision: RevisionSummary | None = None
    latest_recognition: RecognitionOut | None = None


class ScoreResponse(BaseModel):
    song_id: str
    revision: RevisionSummary
    score: dict[str, Any]


class ScorePatch(BaseModel):
    """Full edited score payload; the server validates and appends a revision."""

    score: dict[str, Any]
    message: str = Field(default="", max_length=500)


class ScorePatchResponse(BaseModel):
    song_id: str
    revision: RevisionSummary
    validation: dict[str, Any]


class PlaybackSegmentIn(BaseModel):
    name: str = Field(default="", max_length=40)
    start_bar: int = Field(ge=1)
    end_bar: int = Field(ge=1)
    start_offset_beats: float = Field(default=0.0, ge=0)
    transition_bars: int = Field(default=1, ge=0, le=2)


class SegmentsRequest(BaseModel):
    segments: list[PlaybackSegmentIn] = Field(default_factory=list)


class PlaybackSegmentOut(BaseModel):
    name: str
    start_bar: int
    end_bar: int
    start_offset_beats: float
    transition_bars: int
    start_beat: float
    end_beat: float
    play_from_beat: float


class SegmentsOut(BaseModel):
    song_id: str
    revision: RevisionSummary
    segments: list[PlaybackSegmentOut] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    schema_version: int


class AssetOut(BaseModel):
    id: str
    song_id: str
    kind: str
    path: str
    content_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    created_at: str


class RecognitionStartRequest(BaseModel):
    asset_id: str | None = None
    kind: Literal["staff", "jianpu", "auto"] = "staff"
    enable_secondary_verification: bool = False


class VerificationApplyRequest(BaseModel):
    decisions: dict[str, Any] = Field(default_factory=dict)
    accept_high_confidence: bool = False
    min_confidence: float = Field(default=0.80, ge=0.0, le=1.0)
    message: str = Field(default="", max_length=500)


class VerificationApplyResponse(BaseModel):
    song_id: str
    revision: RevisionSummary
    applied_count: int
    diff: list[dict[str, Any]] = Field(default_factory=list)
    report: dict[str, Any] = Field(default_factory=dict)


class JianpuSvgRequest(BaseModel):
    notes: list[dict[str, Any]] | None = None


class RecognitionOut(BaseModel):
    id: str
    song_id: str
    source_asset_id: str
    status: str
    grade: str | None = None
    manual_review_required: bool = False
    engine: str
    engine_version: str
    mxl_asset_id: str | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    issues: list[dict[str, Any]] = Field(default_factory=list)
    statistics: dict[str, Any] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class ChordCandidateOut(BaseModel):
    root_pc: int
    quality: str
    score: float
    bass_pc: int | None = None
    inversion: int = 0
    symbol: str = ""


class ChordWindowOut(BaseModel):
    index: int
    root_pc: int
    quality: str
    symbol: str
    start_beat: float
    duration: float
    bass_pc: int | None = None
    inversion: int = 0
    source: str
    is_locked: bool
    confidence: float | None = None
    candidates: list[ChordCandidateOut] = Field(default_factory=list)


class ChordAnalysisOut(BaseModel):
    analysis_id: str
    song_id: str
    revision_id: str
    source: str
    digest: str
    key_signature: str
    tonal_center: str
    warnings: list[str] = Field(default_factory=list)
    windows: list[ChordWindowOut] = Field(default_factory=list)


class ChordEditRequest(BaseModel):
    index: int = Field(default=0, ge=0)
    root_pc: int | None = Field(default=None, ge=0, le=11)
    quality: str | None = None
    inversion: int = Field(default=0, ge=0, le=3)
    symbol: str | None = Field(default=None, max_length=24)


class ChordSplitRequest(BaseModel):
    index: int = Field(default=0, ge=0)
    at_beat: float = Field(gt=0)


class ArrangeRequest(BaseModel):
    pattern: str = "texture"
    tempo: float | None = Field(default=None, gt=0, le=300)
    intro_bars: int = Field(default=4, ge=0, le=16)
    outro_bars: int = Field(default=4, ge=0, le=16)
    body_repeats: int = Field(default=1, ge=1, le=8)
    song_sections: bool = False
    expression: bool = True
    melody_mode: Literal["throughout", "guide"] = "guide"
    emotion: Literal["neutral", "passionate", "solemn", "reverent", "joyful"] = "neutral"
    motif_sections: bool = False
    global_density: bool = False
    interlude_bars: int = 0
    interlude_development: Literal["quote", "sequence"] = "quote"
    soundfont: str | None = Field(default=None, max_length=120)
    trim_tail: bool = False
    render_audio: bool = True
    transpose_semitones: int = Field(default=0, ge=-12, le=12)
    target_key: str | None = Field(default=None, max_length=32)


class ArrangementOut(BaseModel):
    id: str
    song_id: str
    score_revision_id: str
    chord_analysis_id: str | None = None
    pattern: str
    tempo: float
    status: str
    engine_version: str
    config: dict[str, Any] = Field(default_factory=dict)
    midi_asset_id: str | None = None
    wav_asset_id: str | None = None
    midi_path: str | None = None
    wav_path: str | None = None
    score: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class TransitionPlanRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=64)
    source_segment_id: str = Field(default="current", max_length=64)
    target_segment: PlaybackSegmentIn
    requested_at_beat: float = Field(ge=0)
    strategy: Literal["immediate", "phrase_end"] = "phrase_end"
    bridge_choice: Literal["direct", "1", "2", "4", "auto"] = "direct"
    intro_offset_beats: float = Field(default=0.0, ge=0)
    render_bridge: bool = False


class TransitionPlanOut(BaseModel):
    plan: dict[str, Any]
    bridge_midi_url: str | None = None
    bridge_audio_url: str | None = None
    bridge_timeline: dict[str, Any] | None = None
    bridge_notes: list[dict[str, Any]] = Field(default_factory=list)


SongDetail.model_rebuild()

