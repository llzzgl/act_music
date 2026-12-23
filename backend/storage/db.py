"""SQLite persistence for the phase-5 workbench.

The schema is intentionally small and explicit.  Every artefact (upload,
recognition output, score revision, arrangement) is an immutable row; edits add
rows and mark dependants stale instead of overwriting history.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from backend.models.song_score import SongScore
from backend.storage.score_codec import score_from_dict, score_to_dict

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    username TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_agent TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS songs (
    id TEXT PRIMARY KEY,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'uploaded',
    latest_recognition_run_id TEXT,
    latest_score_revision_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recognition_runs (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    source_asset_id TEXT,
    engine TEXT NOT NULL DEFAULT 'audiveris',
    engine_version TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    grade TEXT,
    manual_review_required INTEGER NOT NULL DEFAULT 0,
    statistics_json TEXT NOT NULL DEFAULT '{}',
    quality_json TEXT NOT NULL DEFAULT '{}',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    errors_json TEXT NOT NULL DEFAULT '[]',
    issues_json TEXT NOT NULL DEFAULT '[]',
    mxl_asset_id TEXT,
    job_id TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS score_revisions (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    recognition_run_id TEXT,
    parent_revision_id TEXT,
    revision_no INTEGER NOT NULL,
    source TEXT NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 0,
    score_json TEXT NOT NULL,
    note_count INTEGER NOT NULL DEFAULT 0,
    measure_count INTEGER NOT NULL DEFAULT 0,
    key_label TEXT NOT NULL DEFAULT '',
    validation_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chord_analyses (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    score_revision_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'inferred',
    digest TEXT NOT NULL,
    analysis_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS arrangements (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    score_revision_id TEXT NOT NULL,
    chord_analysis_id TEXT,
    config_json TEXT NOT NULL DEFAULT '{}',
    pattern TEXT NOT NULL DEFAULT '',
    tempo REAL NOT NULL DEFAULT 0,
    midi_asset_id TEXT,
    wav_asset_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    engine_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playback_segments (
    song_id TEXT PRIMARY KEY REFERENCES songs(id) ON DELETE CASCADE,
    segments_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    payload_json TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_song ON assets(song_id, kind);
CREATE INDEX IF NOT EXISTS idx_revisions_song ON score_revisions(song_id, revision_no);
CREATE INDEX IF NOT EXISTS idx_runs_song ON recognition_runs(song_id, created_at);
CREATE INDEX IF NOT EXISTS idx_arrangements_song ON arrangements(song_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_usage_user_action ON usage_events(user_id, action, created_at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and initialise) a SQLite database."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    _ensure_column(conn, "recognition_runs", "issues_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "songs", "user_id", "TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_songs_user_updated ON songs(user_id, updated_at)"
    )
    row = conn.execute("SELECT version FROM schema_meta").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,))
    elif int(row["version"]) != SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {row['version']} does not match {SCHEMA_VERSION}"
        )
    conn.commit()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


class Store:
    """Thin repository over the schema; no FastAPI imports."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # -- users / sessions / quotas -------------------------------------
    def create_user(
        self,
        email: str,
        password_hash: str,
        *,
        username: str = "",
        role: str = "user",
    ) -> dict[str, Any]:
        normalized_email = email.strip().lower()
        if not normalized_email or "@" not in normalized_email:
            raise ValueError("invalid email address")
        clean_username = username.strip() or normalized_email.split("@", 1)[0]
        now = _now()
        user_id = _new_id("user")
        self.conn.execute(
            "INSERT INTO users(id, email, username, password_hash, role, is_active,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (user_id, normalized_email, clean_username, password_hash, role, 1, now, now),
        )
        self.conn.commit()
        user = self.get_user(user_id)
        assert user is not None
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _row(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        normalized = email.strip().lower()
        row = self.conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = ?", (normalized,)
        ).fetchone()
        return _row(row) if row else None

    def create_session(
        self,
        user_id: str,
        token_hash: str,
        *,
        expires_at: str,
        user_agent: str = "",
    ) -> None:
        now = _now()
        self.conn.execute(
            "INSERT INTO sessions(token_hash, user_id, user_agent, expires_at, created_at)"
            " VALUES (?,?,?,?,?)",
            (token_hash, user_id, user_agent[:255], expires_at, now),
        )
        self.conn.commit()

    def get_user_by_session_hash(self, token_hash: str) -> dict[str, Any] | None:
        now = _now()
        row = self.conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1 LIMIT 1",
            (token_hash, now),
        ).fetchone()
        return _row(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        self.conn.commit()

    def delete_expired_sessions(self) -> int:
        cur = self.conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_now(),))
        self.conn.commit()
        return int(cur.rowcount or 0)

    def record_usage(self, user_id: str, action: str) -> None:
        self.conn.execute(
            "INSERT INTO usage_events(id, user_id, action, created_at) VALUES (?,?,?,?)",
            (_new_id("use"), user_id, action, _now()),
        )
        self.conn.commit()

    def count_usage_today(self, user_id: str, action: str) -> int:
        day_prefix = _now()[:10]
        row = self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM usage_events "
            "WHERE user_id = ? AND action = ? AND created_at LIKE ?",
            (user_id, action, f"{day_prefix}%"),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def assign_orphan_songs(self, user_id: str) -> int:
        cur = self.conn.execute(
            "UPDATE songs SET user_id = ? WHERE user_id IS NULL", (user_id,)
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    # -- songs ---------------------------------------------------------
    def create_song(self, title: str = "", *, user_id: str | None = None) -> dict[str, Any]:
        now = _now()
        song_id = _new_id("song")
        self.conn.execute(
            "INSERT INTO songs(id, user_id, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (song_id, user_id, title, "uploaded", now, now),
        )
        self.conn.commit()
        return self.get_song(song_id)

    def get_song(self, song_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
        if user_id is not None:
            row = self.conn.execute(
                "SELECT * FROM songs WHERE id = ? AND user_id = ?", (song_id, user_id)
            ).fetchone()
        else:
            row = self.conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
        return _row(row) if row else None

    def list_songs(
        self, limit: int = 50, q: str | None = None, *, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if q and q.strip():
            clauses.append("LOWER(title) LIKE ?")
            params.append(f"%{q.strip().lower()}%")
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM songs {where}ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [_row(row) for row in rows]

    def find_songs_by_title(
        self, title: str, *, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        normalized = title.strip().lower()
        if not normalized:
            return []
        if user_id is not None:
            rows = self.conn.execute(
                "SELECT * FROM songs WHERE user_id = ? AND LOWER(TRIM(title)) = ? "
                "ORDER BY updated_at DESC, created_at DESC",
                (user_id, normalized),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM songs WHERE LOWER(TRIM(title)) = ? "
                "ORDER BY updated_at DESC, created_at DESC",
                (normalized,),
            ).fetchall()
        return [_row(row) for row in rows]

    def enrich_songs_summary(self, songs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not songs:
            return []
        out: list[dict[str, Any]] = []
        for song in songs:
            sid = song["id"]
            rev = self.conn.execute(
                "SELECT note_count, measure_count, key_label FROM score_revisions "
                "WHERE song_id = ? AND is_current = 1 LIMIT 1",
                (sid,),
            ).fetchone()
            rec = None
            if song.get("latest_recognition_run_id"):
                rec = self.conn.execute(
                    "SELECT engine FROM recognition_runs WHERE id = ? LIMIT 1",
                    (song["latest_recognition_run_id"],),
                ).fetchone()
            arr_rows = self.conn.execute(
                "SELECT id, status FROM arrangements WHERE song_id = ? "
                "ORDER BY created_at DESC, rowid DESC",
                (sid,),
            ).fetchall()
            ready_arrs = [r for r in arr_rows if r["status"] == "ready"]
            out.append(
                {
                    **song,
                    "note_count": int(rev["note_count"]) if rev else 0,
                    "measure_count": int(rev["measure_count"]) if rev else 0,
                    "key_label": str(rev["key_label"]) if rev else "",
                    "engine": str(rec["engine"]) if rec else "",
                    "arrangement_count": len(arr_rows),
                    "has_ready_arrangement": len(ready_arrs) > 0,
                    "latest_arrangement_id": str(ready_arrs[0]["id"]) if ready_arrs else None,
                }
            )
        return out

    def set_song_status(self, song_id: str, status: str) -> None:
        self.conn.execute(
            "UPDATE songs SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), song_id),
        )
        self.conn.commit()

    def rename_song(
        self, song_id: str, title: str, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("song title cannot be empty")
        if self.get_song(song_id, user_id=user_id) is None:
            return None
        self.conn.execute(
            "UPDATE songs SET title = ?, updated_at = ? WHERE id = ?",
            (cleaned, _now(), song_id),
        )
        self.conn.commit()
        return self.get_song(song_id, user_id=user_id)

    def delete_song(
        self, song_id: str, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
        song = self.get_song(song_id, user_id=user_id)
        if song is None:
            return None
        asset_rows = self.conn.execute(
            "SELECT * FROM assets WHERE song_id = ?", (song_id,)
        ).fetchall()
        self.conn.execute("DELETE FROM songs WHERE id = ?", (song_id,))
        self.conn.commit()
        return {**song, "removed_assets": [_row(row) for row in asset_rows]}

    def batch_rename_songs(
        self, song_ids: list[str], title: str, *, user_id: str | None = None
    ) -> tuple[list[str], list[str]]:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("song title cannot be empty")
        unique_ids = list(dict.fromkeys(song_ids))
        updated: list[str] = []
        missing: list[str] = []
        now = _now()
        for sid in unique_ids:
            if self.get_song(sid, user_id=user_id) is None:
                missing.append(sid)
                continue
            self.conn.execute(
                "UPDATE songs SET title = ?, updated_at = ? WHERE id = ?",
                (cleaned, now, sid),
            )
            updated.append(sid)
        self.conn.commit()
        return updated, missing

    def batch_delete_songs(
        self, song_ids: list[str], *, user_id: str | None = None
    ) -> tuple[list[str], list[str], list[dict[str, Any]]]:
        unique_ids = list(dict.fromkeys(song_ids))
        deleted: list[str] = []
        missing: list[str] = []
        removed_assets: list[dict[str, Any]] = []
        for sid in unique_ids:
            if self.get_song(sid, user_id=user_id) is None:
                missing.append(sid)
                continue
            asset_rows = self.conn.execute(
                "SELECT * FROM assets WHERE song_id = ?", (sid,)
            ).fetchall()
            removed_assets.extend(_row(row) for row in asset_rows)
            self.conn.execute("DELETE FROM songs WHERE id = ?", (sid,))
            deleted.append(sid)
        self.conn.commit()
        return deleted, missing, removed_assets

    # -- assets --------------------------------------------------------
    def add_asset(
        self,
        song_id: str,
        kind: str,
        path: str | Path,
        *,
        content_type: str = "application/octet-stream",
        size_bytes: int = 0,
        sha256: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        asset_id = _new_id("asset")
        self.conn.execute(
            "INSERT INTO assets(id, song_id, kind, path, content_type, size_bytes, sha256,"
            " meta_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                asset_id,
                song_id,
                kind,
                str(path),
                content_type,
                int(size_bytes),
                sha256,
                json.dumps(meta or {}, ensure_ascii=False),
                _now(),
            ),
        )
        self.conn.commit()
        return self.get_asset(asset_id)

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return _row(row) if row else None

    # -- recognition runs ---------------------------------------------
    def create_recognition_run(
        self,
        song_id: str,
        source_asset_id: str | None,
        *,
        engine: str = "audiveris",
        engine_version: str = "",
        job_id: str | None = None,
    ) -> dict[str, Any]:
        run_id = _new_id("rec")
        self.conn.execute(
            "INSERT INTO recognition_runs(id, song_id, source_asset_id, engine, engine_version,"
            " status, job_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (run_id, song_id, source_asset_id, engine, engine_version, "queued", job_id, _now()),
        )
        self.conn.commit()
        self.conn.execute(
            "UPDATE songs SET latest_recognition_run_id = ?, updated_at = ? WHERE id = ?",
            (run_id, _now(), song_id),
        )
        self.conn.commit()
        return self.get_recognition_run(run_id)

    def get_recognition_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM recognition_runs WHERE id = ?", (run_id,)
        ).fetchone()
        return _row(row) if row else None

    def update_recognition_run(self, run_id: str, **fields: Any) -> dict[str, Any]:
        allowed = {
            "status",
            "grade",
            "manual_review_required",
            "statistics_json",
            "quality_json",
            "warnings_json",
            "errors_json",
            "issues_json",
            "mxl_asset_id",
            "started_at",
            "finished_at",
            "engine",
            "engine_version",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unsupported recognition fields: {sorted(unknown)}")
        if not fields:
            return self.get_recognition_run(run_id)
        columns = ", ".join(f"{name} = ?" for name in fields)
        values = [int(value) if isinstance(value, bool) else value for value in fields.values()]
        self.conn.execute(
            f"UPDATE recognition_runs SET {columns} WHERE id = ?", (*values, run_id)
        )
        self.conn.commit()
        return self.get_recognition_run(run_id)

    # -- score revisions ----------------------------------------------
    def add_revision(
        self,
        song_id: str,
        score: SongScore,
        *,
        source: str = "omr",
        recognition_run_id: str | None = None,
        parent_revision_id: str | None = None,
        validation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(revision_no), 0) AS n FROM score_revisions WHERE song_id = ?",
            (song_id,),
        ).fetchone()
        revision_no = int(row["n"]) + 1
        revision_id = _new_id("rev")
        now = _now()
        self.conn.execute(
            "UPDATE score_revisions SET is_current = 0 WHERE song_id = ?", (song_id,)
        )
        self.conn.execute(
            "INSERT INTO score_revisions(id, song_id, recognition_run_id, parent_revision_id,"
            " revision_no, source, is_current, score_json, note_count, measure_count,"
            " key_label, validation_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                revision_id,
                song_id,
                recognition_run_id,
                parent_revision_id,
                revision_no,
                source,
                1,
                json.dumps(score_to_dict(score), ensure_ascii=False),
                len(score.all_notes),
                len(score.measures),
                score.key,
                json.dumps(validation or {}, ensure_ascii=False),
                now,
            ),
        )
        self.conn.execute(
            "UPDATE songs SET latest_score_revision_id = ?, updated_at = ? WHERE id = ?",
            (revision_id, now, song_id),
        )
        self.conn.execute(
            "UPDATE chord_analyses SET status = 'stale'"
            " WHERE song_id = ? AND score_revision_id != ?",
            (song_id, revision_id),
        )
        self.conn.execute(
            "UPDATE arrangements SET status = 'stale'"
            " WHERE song_id = ? AND score_revision_id != ?",
            (song_id, revision_id),
        )
        self.conn.commit()
        return self.get_revision(revision_id)

    def get_revision(self, revision_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM score_revisions WHERE id = ?", (revision_id,)
        ).fetchone()
        return _row(row) if row else None

    def list_revisions(self, song_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM score_revisions WHERE song_id = ? ORDER BY revision_no",
            (song_id,),
        ).fetchall()
        return [_row(row) for row in rows]

    def current_score(self, song_id: str) -> tuple[dict[str, Any], SongScore] | None:
        row = self.conn.execute(
            "SELECT * FROM score_revisions WHERE song_id = ? AND is_current = 1 LIMIT 1",
            (song_id,),
        ).fetchone()
        if row is None:
            return None
        revision = _row(row)
        return revision, score_from_dict(json.loads(revision["score_json"]))

    # -- playback segments ---------------------------------------------
    def get_segments(self, song_id: str) -> list[dict[str, Any]] | None:
        row = self.conn.execute(
            "SELECT segments_json FROM playback_segments WHERE song_id = ?", (song_id,)
        ).fetchone()
        if row is None:
            return None
        data = json.loads(row["segments_json"])
        return data if isinstance(data, list) else []

    def save_segments(self, song_id: str, segments: list[dict[str, Any]]) -> None:
        self.conn.execute(
            "INSERT INTO playback_segments(song_id, segments_json, updated_at)"
            " VALUES (?,?,?)"
            " ON CONFLICT(song_id) DO UPDATE SET"
            " segments_json = excluded.segments_json, updated_at = excluded.updated_at",
            (song_id, json.dumps(segments, ensure_ascii=False), _now()),
        )
        self.conn.commit()

    # -- chord analyses / arrangements --------------------------------
    def add_chord_analysis(
        self,
        song_id: str,
        score_revision_id: str,
        *,
        digest: str,
        analysis: dict[str, Any],
        source: str = "inferred",
    ) -> dict[str, Any]:
        analysis_id = _new_id("chord")
        self.conn.execute(
            "INSERT INTO chord_analyses(id, song_id, score_revision_id, source, digest,"
            " analysis_json, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                analysis_id,
                song_id,
                score_revision_id,
                source,
                digest,
                json.dumps(analysis, ensure_ascii=False),
                "active",
                _now(),
            ),
        )
        self.conn.commit()
        return self.get_chord_analysis(analysis_id)

    def get_chord_analysis(self, analysis_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM chord_analyses WHERE id = ?", (analysis_id,)
        ).fetchone()
        return _row(row) if row else None

    def latest_chord_analysis(
        self, song_id: str, score_revision_id: str | None = None
    ) -> dict[str, Any] | None:
        if score_revision_id is None:
            row = self.conn.execute(
                "SELECT * FROM chord_analyses WHERE song_id = ?"
                " ORDER BY rowid DESC LIMIT 1",
                (song_id,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM chord_analyses WHERE song_id = ? AND score_revision_id = ?"
                " ORDER BY rowid DESC LIMIT 1",
                (song_id, score_revision_id),
            ).fetchone()
        return _row(row) if row else None

    def list_chord_analyses(self, song_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM chord_analyses WHERE song_id = ? ORDER BY rowid DESC",
            (song_id,),
        ).fetchall()
        return [_row(row) for row in rows]

    def mark_arrangements_stale(self, analysis_id: str) -> None:
        self.conn.execute(
            "UPDATE arrangements SET status = 'stale' WHERE chord_analysis_id = ?",
            (analysis_id,),
        )
        self.conn.commit()

    def add_arrangement(
        self,
        song_id: str,
        score_revision_id: str,
        *,
        chord_analysis_id: str | None = None,
        config: dict[str, Any] | None = None,
        pattern: str = "",
        tempo: float = 0.0,
        engine_version: str = "",
    ) -> dict[str, Any]:
        arrangement_id = _new_id("arr")
        self.conn.execute(
            "INSERT INTO arrangements(id, song_id, score_revision_id, chord_analysis_id,"
            " config_json, pattern, tempo, status, engine_version, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                arrangement_id,
                song_id,
                score_revision_id,
                chord_analysis_id,
                json.dumps(config or {}, ensure_ascii=False),
                pattern,
                float(tempo),
                "queued",
                engine_version,
                _now(),
            ),
        )
        self.conn.commit()
        return self.get_arrangement(arrangement_id)

    def get_arrangement(self, arrangement_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM arrangements WHERE id = ?", (arrangement_id,)
        ).fetchone()
        return _row(row) if row else None

    def list_arrangements(self, song_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM arrangements WHERE song_id = ?"
            " ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (song_id, limit),
        ).fetchall()
        return [_row(row) for row in rows]

    def update_arrangement(self, arrangement_id: str, **fields: Any) -> dict[str, Any]:
        allowed = {"status", "midi_asset_id", "wav_asset_id", "engine_version"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unsupported arrangement fields: {sorted(unknown)}")
        if fields:
            columns = ", ".join(f"{name} = ?" for name in fields)
            self.conn.execute(
                f"UPDATE arrangements SET {columns} WHERE id = ?",
                (*fields.values(), arrangement_id),
            )
            self.conn.commit()
        return self.get_arrangement(arrangement_id)

    def delete_arrangement(self, arrangement_id: str) -> dict[str, Any] | None:
        row = self.get_arrangement(arrangement_id)
        if row is None:
            return None
        asset_ids = [
            aid for aid in (row.get("midi_asset_id"), row.get("wav_asset_id")) if aid
        ]
        self.conn.execute("DELETE FROM arrangements WHERE id = ?", (arrangement_id,))
        removed_assets: list[dict[str, Any]] = []
        for aid in asset_ids:
            ref = self.conn.execute(
                "SELECT 1 FROM arrangements WHERE midi_asset_id = ? OR wav_asset_id = ? LIMIT 1",
                (aid, aid),
            ).fetchone()
            if ref is None:
                asset = self.get_asset(aid)
                if asset is not None:
                    removed_assets.append(asset)
                    self.conn.execute("DELETE FROM assets WHERE id = ?", (aid,))
        self.conn.commit()
        return {**row, "removed_assets": removed_assets}

    # -- jobs ----------------------------------------------------------
    def create_job(self, song_id: str, kind: str, payload: dict[str, Any] | None = None) -> dict:
        job_id = _new_id("job")
        now = _now()
        self.conn.execute(
            "INSERT INTO jobs(id, song_id, kind, status, payload_json, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (job_id, song_id, kind, "queued", json.dumps(payload or {}, ensure_ascii=False), now, now),
        )
        self.conn.commit()
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row(row) if row else None

    def update_job(self, job_id: str, status: str, *, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE id = ?",
            (status, error, _now(), job_id),
        )
        self.conn.commit()

    def list_jobs(self, song_id: str | None = None) -> list[dict[str, Any]]:
        if song_id:
            rows = self.conn.execute(
                "SELECT * FROM jobs WHERE song_id = ? ORDER BY created_at", (song_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM jobs ORDER BY created_at").fetchall()
        return [_row(row) for row in rows]

    def close(self) -> None:
        self.conn.close()


def rows_to_lists(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [_row(row) for row in rows]
