"""Service layer: uploads, background recognition, chord editing and rendering."""

from backend.services.assets import MAX_UPLOAD_BYTES, UploadError, save_original
from backend.services.chord_service import (
    ChordEditError,
    edit_window,
    get_analysis,
    recompute_analysis,
    render_arrangement,
    restore_all,
    restore_window,
    split_window,
)
from backend.services.recognition_service import (
    RecognitionStartError,
    start_recognition,
)

__all__ = [
    "MAX_UPLOAD_BYTES",
    "ChordEditError",
    "RecognitionStartError",
    "UploadError",
    "edit_window",
    "get_analysis",
    "recompute_analysis",
    "render_arrangement",
    "restore_all",
    "restore_window",
    "save_original",
    "split_window",
    "start_recognition",
]
