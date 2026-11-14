"""Persistence helpers for the workbench (SQLite + JSON score codec)."""

from backend.storage.db import SCHEMA_VERSION, Store, connect, init_db
from backend.storage.score_codec import score_from_dict, score_to_dict

__all__ = [
    "SCHEMA_VERSION",
    "Store",
    "connect",
    "init_db",
    "score_from_dict",
    "score_to_dict",
]
