"""FastAPI application factory for the phase-5 workbench."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.api.routes import router
from backend.storage.db import Store, connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "storage" / "app" / "midi.sqlite3"


def create_app(
    *,
    store: Store | None = None,
    db_path: str | Path | None = None,
) -> FastAPI:
    """Build the app; tests inject a store backed by a temporary database."""
    resolved_db = Path(db_path) if db_path else Path(
        os.environ.get("MIDI_DB_PATH", DEFAULT_DB_PATH)
    )
    owned = store is None
    active_store = store if store is not None else Store(connect(resolved_db))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = active_store
        yield
        if owned:
            app.state.store.close()

    app = FastAPI(title="AI Piano Workbench", version="0.5.0", lifespan=lifespan)
    app.state.store = active_store
    app.state.db_path = str(resolved_db)
    app.include_router(router)

    @app.exception_handler(ValueError)
    async def value_error_handler(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={"error": {"code": "invalid_request", "message": str(exc)}},
        )

    @app.get("/", include_in_schema=False)
    def root() -> dict[str, Any]:
        return {
            "name": "AI Piano Workbench",
            "phase": "5",
            "milestone": "M5.0",
            "docs": "/docs",
            "health": "/api/v1/health",
        }

    return app
