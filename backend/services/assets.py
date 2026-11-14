"""Upload storage for the workbench.

Files are stored under a server-generated name (content hash), never under the
user's original filename.  The returned asset row records the path and sha256.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from backend.storage.db import Store

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ASSET_ROOT = PROJECT_ROOT / "storage" / "app" / "assets"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".pdf"}
_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".bmp": "image/bmp",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


class UploadError(ValueError):
    """Raised when an upload is too large or has an unsupported type."""


def save_original(
    store: Store,
    song_id: str,
    data: bytes,
    *,
    filename: str,
    content_type: str | None = None,
    asset_root: str | Path | None = None,
) -> dict:
    if not data:
        raise UploadError("uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(f"uploaded file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadError(
            f"unsupported file type {suffix or '(none)'}; "
            "expected PNG/JPG/TIFF/BMP/WebP/PDF"
        )

    digest = hashlib.sha256(data).hexdigest()
    root = Path(asset_root) if asset_root else DEFAULT_ASSET_ROOT
    directory = root / song_id / "original"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{digest[:16]}{suffix}"
    if not target.exists():
        target.write_bytes(data)

    return store.add_asset(
        song_id,
        "original",
        target,
        content_type=content_type or _CONTENT_TYPES[suffix],
        size_bytes=len(data),
        sha256=digest,
        meta={"original_filename": Path(filename).name, "suffix": suffix},
    )
