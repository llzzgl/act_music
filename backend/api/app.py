"""FastAPI application factory for the phase-5 workbench."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.auth_routes import router as auth_router
from backend.api.routes import router
from backend.config.auth_config import AuthConfig
from backend.config.env import load_project_env
from backend.security import SecurityHardeningMiddleware
from backend.storage.db import SCHEMA_VERSION, Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "storage" / "app" / "midi.sqlite3"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def create_app(
    *,
    store: Store | None = None,
    db_path: str | Path | None = None,
    auth_config: AuthConfig | None = None,
) -> FastAPI:
    """Build the app; tests inject a store backed by a temporary database."""
    load_project_env()
    resolved_db = Path(db_path) if db_path else Path(
        os.environ.get("MIDI_DB_PATH", DEFAULT_DB_PATH)
    )
    resolved_auth = auth_config if auth_config is not None else AuthConfig.from_env()
    owned = store is None
    active_store = store if store is not None else Store(connect(resolved_db))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = active_store
        app.state.auth_config = resolved_auth
        yield
        if owned:
            app.state.store.close()

    app = FastAPI(title="AI Piano Workbench", version="0.5.0", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(SecurityHardeningMiddleware)
    app.state.store = active_store
    app.state.db_path = str(resolved_db)
    app.state.auth_config = resolved_auth
    app.include_router(auth_router)
    app.include_router(router)
    if FRONTEND_DIST.is_dir():
        app.mount("/app", StaticFiles(directory=FRONTEND_DIST, html=True), name="workbench")

    @app.exception_handler(ValueError)
    async def value_error_handler(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "invalid_request", "message": str(exc)}},
        )

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, Any]:
        app.state.store.conn.execute("SELECT 1").fetchone()
        return {"status": "ok", "schema_version": SCHEMA_VERSION}

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, Any]:
        return {
            "name": "AI Piano Workbench",
            "phase": "5",
            "milestone": "M5.2",
            "workbench": "/app/",
            "docs": "/docs",
            "health": "/api/v1/health",
            "auth_required": resolved_auth.auth_required,
        }

    return app
