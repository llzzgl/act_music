"""Phase-5 workbench API (M5.0 skeleton)."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse

from backend.api.schemas import (
    ArrangementOut,
    ArrangeRequest,
    AssetOut,
    ChordAnalysisOut,
    ChordCandidateOut,
    ChordEditRequest,
    ChordSplitRequest,
    ChordWindowOut,
    HealthResponse,
    RecognitionOut,
    RecognitionStartRequest,
    RevisionSummary,
    ScorePatch,
    ScorePatchResponse,
    ScoreResponse,
    SegmentsOut,
    SegmentsRequest,
    SongCreate,
    SongDetail,
    SongOut,
    TransitionPlanOut,
    TransitionPlanRequest,
)
from backend.audio.audio_renderer import AudioRenderError, list_soundfonts, resolve_soundfont
from backend.music.musicxml_export import MUSICXML_MEDIA_TYPE, export_musicxml
from backend.music.phrase_analysis import analyze_bar_pickup
from backend.services import chord_service, segment_service
from backend.services.assets import save_original
from backend.services.recognition_service import start_recognition
from backend.services.score_edit import ScoreEditError, apply_score_edit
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
    latest = None
    if song.get("latest_recognition_run_id"):
        row = store.get_recognition_run(song["latest_recognition_run_id"])
        if row is not None:
            latest = _recognition_out(row)
    return SongDetail(
        **SongOut(**song).model_dump(),
        current_revision=_revision_summary(current[0]) if current else None,
        latest_recognition=latest,
    )


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", schema_version=SCHEMA_VERSION)


@router.get("/soundfonts")
def get_soundfonts() -> list[dict[str, Any]]:
    return list_soundfonts()


@router.get("/songs/{song_id}/pickup")
def get_bar_pickup(song_id: str, start_bar: int, store: StoreDep) -> dict[str, Any]:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise HTTPException(status_code=404, detail="song has no confirmed score revision")
    _revision, score = current
    pickup_beats, start_offset_beats = analyze_bar_pickup(score, start_bar)
    return {
        "song_id": song_id,
        "start_bar": start_bar,
        "pickup_beats": pickup_beats,
        "start_offset_beats": start_offset_beats,
    }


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


@router.get("/songs/{song_id}/segments", response_model=SegmentsOut)
def get_segments(song_id: str, store: StoreDep) -> SegmentsOut:
    try:
        revision, _score, segments = segment_service.load_segments(store, song_id)
    except segment_service.SegmentError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return SegmentsOut(
        song_id=song_id,
        revision=_revision_summary(revision),
        segments=segments,
    )


@router.put("/songs/{song_id}/segments", response_model=SegmentsOut)
def put_segments(
    song_id: str,
    body: SegmentsRequest,
    store: StoreDep,
) -> SegmentsOut:
    try:
        revision, _score, segments = segment_service.replace_segments(
            store,
            song_id,
            [item.model_dump() for item in body.segments],
        )
    except segment_service.SegmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SegmentsOut(
        song_id=song_id,
        revision=_revision_summary(revision),
        segments=segments,
    )


@router.get("/songs/{song_id}/revisions", response_model=list[RevisionSummary])
def list_revisions(song_id: str, store: StoreDep) -> list[RevisionSummary]:
    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    return [_revision_summary(row) for row in store.list_revisions(song_id)]


@router.patch("/songs/{song_id}/score", response_model=ScorePatchResponse)
def patch_score(song_id: str, body: ScorePatch, store: StoreDep) -> ScorePatchResponse:
    """Append a manual revision from a full edited score payload.

    The OMR revision stays immutable; measure-grid changes are rejected here and
    belong to a later milestone.
    """

    try:
        revision, _score = apply_score_edit(store, song_id, body.score, message=body.message)
    except ScoreEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    import json

    validation = json.loads(revision.get("validation_json") or "{}")
    return ScorePatchResponse(
        song_id=song_id,
        revision=_revision_summary(revision),
        validation=validation,
    )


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
        issues=load("issues_json", []),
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
            kind=body.kind if body else "staff",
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


@router.get("/assets/{asset_id}/file", response_class=FileResponse)
def get_asset_file(asset_id: str, store: StoreDep) -> FileResponse:
    asset = store.get_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail=f"asset not found: {asset_id}")
    path = Path(asset["path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="asset file is missing on disk")
    return FileResponse(
        path,
        media_type=asset.get("content_type") or "application/octet-stream",
        filename=path.name,
    )


def _mxl_to_xml(path: Path) -> str:
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith((".xml", ".musicxml"))]
            if not names:
                raise ValueError("compressed MusicXML contains no XML part")
            preferred = [name for name in names if not name.startswith("META-INF/")]
            return archive.read(preferred[0] if preferred else names[0]).decode("utf-8")
    return path.read_text(encoding="utf-8")


@router.get("/songs/{song_id}/score/musicxml", response_class=PlainTextResponse)
def get_score_musicxml(
    song_id: str,
    store: StoreDep,
    source: Literal["recognition", "revision"] = "recognition",
    download: bool = False,
) -> PlainTextResponse:
    """Return the recognized MusicXML or render the current revision as MusicXML.

    ``source=recognition`` (default) returns the immutable OMR asset with its
    original notation. ``source=revision`` re-renders the current ``SongScore``
    so manual note corrections are what the score viewer shows.
    """
    song = store.get_song(song_id)
    if song is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise HTTPException(status_code=404, detail="song has no confirmed score revision")
    revision, score = current
    headers = {
        "X-Score-Revision": str(revision["revision_no"]),
        "X-Score-Source": str(revision["source"]),
    }
    if download:
        headers["Content-Disposition"] = (
            f'attachment; filename="{song_id}-r{revision["revision_no"]}.musicxml"'
        )

    if source == "revision":
        try:
            exported = export_musicxml(score, title=song["title"] or score.title)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        headers["X-Export-Warnings"] = str(len(exported.warnings))
        return PlainTextResponse(
            exported.xml, media_type=MUSICXML_MEDIA_TYPE, headers=headers
        )

    run_id = revision.get("recognition_run_id")
    if not run_id:
        raise HTTPException(status_code=404, detail="current revision has no recognition run")
    run = store.get_recognition_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="recognition run not found")
    if not run.get("mxl_asset_id"):
        # Jianpu recognisers produce a SongScore directly without a .mxl file;
        # render MusicXML from the stored SongScore so the score viewer works.
        try:
            exported = export_musicxml(score, title=song["title"] or score.title)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        headers["X-Export-Warnings"] = str(len(exported.warnings))
        return PlainTextResponse(
            exported.xml, media_type=MUSICXML_MEDIA_TYPE, headers=headers
        )
    asset = store.get_asset(run["mxl_asset_id"])
    if asset is None:
        raise HTTPException(status_code=404, detail="MusicXML asset not found")
    try:
        xml = _mxl_to_xml(Path(asset["path"]))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=422, detail=f"cannot read MusicXML: {exc}") from exc
    return PlainTextResponse(xml, media_type=MUSICXML_MEDIA_TYPE, headers=headers)


def _chord_out(row: dict[str, Any], analysis: Any) -> ChordAnalysisOut:
    from backend.models.chord_event import candidate_to_dict

    windows = [
        ChordWindowOut(
            index=index,
            root_pc=event.root_pc,
            quality=event.quality,
            symbol=event.symbol,
            start_beat=event.start_beat,
            duration=event.duration,
            bass_pc=event.bass_pc,
            inversion=event.inversion,
            source=event.source.value,
            is_locked=event.is_locked,
            confidence=event.confidence,
            candidates=[ChordCandidateOut(**candidate_to_dict(item)) for item in event.candidates],
        )
        for index, event in enumerate(analysis.events)
    ]
    return ChordAnalysisOut(
        analysis_id=row["id"],
        song_id=row["song_id"],
        revision_id=row["score_revision_id"],
        source=row["source"],
        digest=row["digest"],
        key_signature=analysis.key_signature,
        tonal_center=analysis.tonal_center,
        warnings=list(analysis.warnings),
        windows=windows,
    )


def _chord_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/songs/{song_id}/chords", response_model=ChordAnalysisOut)
def get_chords(song_id: str, store: StoreDep) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.get_analysis(store, song_id)
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.post("/songs/{song_id}/chords/recompute", response_model=ChordAnalysisOut)
def recompute_chords(song_id: str, store: StoreDep) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.recompute_analysis(store, song_id)
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.patch("/songs/{song_id}/chords/{index}", response_model=ChordAnalysisOut)
def edit_chord(
    song_id: str, index: int, payload: ChordEditRequest, store: StoreDep
) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.edit_window(
            store,
            song_id,
            index,
            root_pc=payload.root_pc,
            quality=payload.quality,
            inversion=payload.inversion,
            symbol=payload.symbol,
        )
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.post("/songs/{song_id}/chords/{index}/split", response_model=ChordAnalysisOut)
def split_chord(
    song_id: str, index: int, payload: ChordSplitRequest, store: StoreDep
) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.split_window(store, song_id, index, payload.at_beat)
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.post("/songs/{song_id}/chords/{index}/restore", response_model=ChordAnalysisOut)
def restore_chord(song_id: str, index: int, store: StoreDep) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.restore_window(store, song_id, index)
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.post("/songs/{song_id}/chords/restore-all", response_model=ChordAnalysisOut)
def restore_chords(song_id: str, store: StoreDep) -> ChordAnalysisOut:
    try:
        row, analysis = chord_service.restore_all(store, song_id)
    except chord_service.ChordEditError as exc:
        raise _chord_error(exc) from exc
    return _chord_out(row, analysis)


@router.post("/songs/{song_id}/arrangements", response_model=ArrangementOut)
def create_arrangement(
    song_id: str, payload: ArrangeRequest, store: StoreDep
) -> ArrangementOut:
    try:
        sf_path = resolve_soundfont(payload.soundfont)
        out = chord_service.render_arrangement(
            store,
            song_id,
            pattern=payload.pattern,
            tempo=payload.tempo,
            intro_bars=payload.intro_bars,
            outro_bars=payload.outro_bars,
            body_repeats=payload.body_repeats,
            song_sections=payload.song_sections,
            expression=payload.expression,
            melody_mode=payload.melody_mode,
            emotion=payload.emotion,
            motif_sections=payload.motif_sections,
            global_density=payload.global_density,
            interlude_bars=payload.interlude_bars,
            interlude_development=payload.interlude_development,
            soundfont=sf_path,
            trim_tail=payload.trim_tail,
            render_audio=payload.render_audio,
            transpose_semitones=payload.transpose_semitones,
            target_key=payload.target_key,
        )
    except (chord_service.ChordEditError, AudioRenderError, ValueError) as exc:
        raise _chord_error(exc) from exc
    return ArrangementOut(**out)


@router.get("/songs/{song_id}/arrangements", response_model=list[ArrangementOut])
def list_arrangements(song_id: str, store: StoreDep) -> list[ArrangementOut]:
    return [ArrangementOut(**item) for item in chord_service.list_arrangements(store, song_id)]


@router.get("/arrangements/{arrangement_id}", response_model=ArrangementOut)
def get_arrangement(arrangement_id: str, store: StoreDep) -> ArrangementOut:
    row = store.get_arrangement(arrangement_id)
    if row is None:
        raise HTTPException(status_code=404, detail="arrangement not found")
    midi_path = None
    wav_path = None
    if row.get("midi_asset_id"):
        asset = store.get_asset(row["midi_asset_id"])
        midi_path = Path(asset["path"]) if asset else None
    if row.get("wav_asset_id"):
        asset = store.get_asset(row["wav_asset_id"])
        wav_path = Path(asset["path"]) if asset else None
    return ArrangementOut(
        **chord_service.arrangement_out(row, midi_path=midi_path, wav_path=wav_path)
    )


def _arrangement_file(store: Store, arrangement_id: str, kind: str) -> FileResponse:
    row = store.get_arrangement(arrangement_id)
    if row is None:
        raise HTTPException(status_code=404, detail="arrangement not found")
    asset_id = row.get(f"{kind}_asset_id")
    asset = store.get_asset(asset_id) if asset_id else None
    if asset is None:
        label = "MIDI" if kind == "midi" else "WAV"
        raise HTTPException(status_code=404, detail=f"arrangement has no {label} asset")
    media = "audio/midi" if kind == "midi" else "audio/wav"
    return FileResponse(asset["path"], media_type=media, filename=Path(asset["path"]).name)


@router.get("/arrangements/{arrangement_id}/midi")
def get_arrangement_midi(arrangement_id: str, store: StoreDep) -> FileResponse:
    return _arrangement_file(store, arrangement_id, "midi")


@router.get("/arrangements/{arrangement_id}/audio")
def get_arrangement_audio(arrangement_id: str, store: StoreDep) -> FileResponse:
    return _arrangement_file(store, arrangement_id, "wav")


@router.delete("/arrangements/{arrangement_id}")
def delete_arrangement(arrangement_id: str, store: StoreDep) -> dict[str, Any]:
    try:
        return chord_service.delete_arrangement(store, arrangement_id)
    except chord_service.ChordEditError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/songs/{song_id}/transition-plan", response_model=TransitionPlanOut)
def create_transition_plan(
    song_id: str, payload: TransitionPlanRequest, store: StoreDep
) -> TransitionPlanOut:
    from backend.music.bridge_generator import generate_bridge
    from backend.music.transition_engine import plan_transition

    if store.get_song(song_id) is None:
        raise HTTPException(status_code=404, detail=f"song not found: {song_id}")
    current = store.current_score(song_id)
    if current is None:
        raise HTTPException(status_code=404, detail="song has no confirmed score revision")
    _revision, score = current
    try:
        plan = plan_transition(
            score,
            request_id=payload.request_id,
            source_segment_id=payload.source_segment_id,
            target_segment=payload.target_segment.model_dump(),
            requested_at_beat=payload.requested_at_beat,
            strategy=payload.strategy,
            bridge_choice=payload.bridge_choice,
            intro_offset_beats=payload.intro_offset_beats,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    bridge_midi_url: str | None = None
    bridge_audio_url: str | None = None
    bridge_timeline: dict[str, Any] | None = None
    bridge_notes: list[dict[str, Any]] = []
    plan_dict = plan.as_dict()

    if plan.bridge_enabled and plan.target_entry is not None and plan.bridge_plan_id is not None:
        generated = generate_bridge(
            score,
            bridge_plan_id=plan.bridge_plan_id,
            source_beat=plan.source_release_beat,
            target_entry=plan.target_entry,
            cadence_type=(
                plan.source_phrase_end.cadence_type if plan.source_phrase_end else "PAC"
            ),
            length_choice=payload.bridge_choice,
        )
        plan_dict["bridge_plan"] = generated.plan.as_dict()
        bridge_timeline = generated.score.timeline().as_dict()
        bridge_notes = [
            {
                "midi": note.pitch,
                "beat": round(note.start_beat, 4),
                "beats": round(note.duration, 4),
                "velocity": round(note.velocity / 127.0, 4),
                "hand": "right" if note.voice == 0 else "left",
                "role": note.role,
            }
            for note in generated.score.all_notes
        ]
        if payload.render_bridge:
            bridge_dir = chord_service.DEFAULT_ASSET_ROOT / song_id / "bridges"
            bridge_dir.mkdir(parents=True, exist_ok=True)
            midi_path = bridge_dir / f"{plan.bridge_plan_id}.mid"
            chord_service.write_midi(generated.score, midi_path)
            midi_asset = store.add_asset(
                song_id,
                "midi",
                str(midi_path),
                content_type="audio/midi",
                size_bytes=midi_path.stat().st_size,
            )
            bridge_midi_url = f"/api/v1/assets/{midi_asset['id']}/file"
            try:
                wav_path = bridge_dir / f"{plan.bridge_plan_id}.wav"
                chord_service.render_midi_to_wav(midi_path, wav_path)
                wav_asset = store.add_asset(
                    song_id,
                    "audio",
                    str(wav_path),
                    content_type="audio/wav",
                    size_bytes=wav_path.stat().st_size,
                )
                bridge_audio_url = f"/api/v1/assets/{wav_asset['id']}/file"
            except Exception:  # noqa: BLE001 - MIDI bridge notes remain usable
                bridge_audio_url = None

    return TransitionPlanOut(
        plan=plan_dict,
        bridge_midi_url=bridge_midi_url,
        bridge_audio_url=bridge_audio_url,
        bridge_timeline=bridge_timeline,
        bridge_notes=bridge_notes,
    )
