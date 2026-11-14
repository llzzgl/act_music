"""ASGI entry point: ``uvicorn backend.main:app``."""

from __future__ import annotations

from backend.api.app import create_app

app = create_app()
