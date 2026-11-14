"""Request/response models for the workbench API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SongCreate(BaseModel):
    title: str = Field(default="", max_length=200)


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


SongDetail.model_rebuild()

