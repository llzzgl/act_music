"""Phase-5 workbench API (M5.0 skeleton)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from backend.api.schemas import (
    AssetOut,
    HealthResponse,
    RecognitionOut,
    RecognitionStartRequest,
    RevisionSummary,
    ScoreResponse,
    SongCreate,
    SongDetail,
    SongOut,
)
from backend.services.assets import save_original
from backend.services.recognition_service import start_recognition
from backend.storage.db import SCHEMA_VERSION, Store

router = APIRouter(prefix="/api/v1")


def get_store(request: Request) -> Store:
    return request.app.state.store


StoreDep = Annotated[Store, Depends(get_store)]


def _revision_summary(row: dict[str, Any]) -> RevisionSummary:
    return RevisionSummary(
        id=row["id"],
        revision_no=int(row["revision_no"]),
        source=row["source"],
        is_current=bool(row["is_current"]),
        note_count=int(row["note_count"]),
        measure_count=int(row["measure_count"]),
        key_label=row["key_label"],
        created_at=row["created_at"],
        parent_revision_id=row.get("parent_revision_id"),
    )


def _detail(store: Store, song: dict[str, Any]) -> SongDetail:
    current = store.current_score(song["id"])
    return SongDetail(
        **SongOut(**song).model_dump(),
        current_revision=_revision_summary(current[0]) if current else None,
    )


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", schema_version=SCHEMA_VERSION)


@router.post("/songs", response_model=SongOut, status_code=201)
def create_song(body: SongCreate, store: StoreDep) -> SongOut:
    return SongOut(**store.create_song(body.title.strip()))


@router.get("/songs", response_model=list[SongOut])
def list_songs(store: StoreDep, limit: int = 50) -> list[SongOut]:
    limit = max(1, min(limit, 200))
    return [SongOut(**song) for song in store.list_songs(limit)]


@router.get("/songs/{song_id}", response_model=SongDetail)
def get_song(song_id: str, store: StoreDep) -> SongDetail:
    song = store.get_song(song_id)
    if song is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    return _detail(store, song)


@router.get("/songs/{song_id}/score", response_model=ScoreResponse)
def get_score(song_id: str, store: StoreDep) -> ScoreResponse:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise HTTPException(status_code=404, detail="song has no confirmed score revision")
    revision, score = current
    from backend.storage.score_codec import score_to_dict

    return ScoreResponse(
        song_id=song_id,
        revision=_revision_summary(revision),
        score=score_to_dict(score),
    )


@router.get("/songs/{song_id}/revisions", response_model=list[RevisionSummary])
def list_revisions(song_id: str, store: StoreDep) -> list[RevisionSummary]:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    return [_revision_summary(row) for row in store.list_revisions(song_id)]


def _recognition_out(row: dict[str, Any]) -> RecognitionOut:
    import json

    def load(key: str, default: Any) -> Any:
        raw = row.get(key)
        return json.loads(raw) if raw else default

    return RecognitionOut(
        id=row["id"],
        song_id=row["song_id"],
        source_asset_id=row["source_asset_id"],
        status=row["status"],
        grade=row.get("grade"),
        manual_review_required=bool(row.get("manual_review_required")),
        engine=row["engine"],
        engine_version=row["engine_version"],
        mxl_asset_id=row.get("mxl_asset_id"),
        warnings=load("warnings_json", []),
        errors=load("errors_json", []),
        statistics=load("statistics_json", {}),
        quality=load("quality_json", {}),
        created_at=row["created_at"],
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
    )


@router.post("/songs/{song_id}/assets", response_model=AssetOut, status_code=201)
def upload_asset(
    song_id: str,
    store: StoreDep,
    file: Annotated[UploadFile, File(...)],
) -> AssetOut:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    data = file.file.read()
    try:
        asset = save_original(
            store,
            song_id,
            data,
            filename=file.filename or "upload",
            content_type=file.content_type,
        )
    except Exception as exc:  # UploadError or OSError writing the asset
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AssetOut(**asset)


@router.post("/songs/{song_id}/recognitions", response_model=RecognitionOut, status_code=202)
def create_recognition(
    song_id: str,
    request: Request,
    store: StoreDep,
    body: RecognitionStartRequest | None = None,
) -> RecognitionOut:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    try:
        run = start_recognition(
            store,
            song_id,
            asset_id=body.asset_id if body else None,
            db_path=request.app.state.db_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = store.get_recognition_run(run["id"])
    assert row is not None
    return _recognition_out(row)


@router.get("/recognitions/{run_id}", response_model=RecognitionOut)
def get_recognition(run_id: str, store: StoreDep) -> RecognitionOut:
    row = store.get_recognition_run(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"recognition run not found: {run_id}")
    return _recognition_out(row)
