"""Persistent SQLite store for background media generation jobs."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
import sqlite3
import uuid

from services.video_studio_store import DEFAULT_STUDIO_DB, resolve_studio_db_path
from utils.logger import get_logger

_log = get_logger("media_job_store")

JOB_STATES = (
    "QUEUED",
    "PLANNING",
    "GENERATING_REFERENCE_IMAGES",
    "GENERATING_SCENES",
    "GENERATING_VOICEOVER",
    "GENERATING_AUDIO",
    "ASSEMBLING",
    "RENDERING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
)

ACTIVE_JOB_STATES = {
    "QUEUED",
    "PLANNING",
    "GENERATING_REFERENCE_IMAGES",
    "GENERATING_SCENES",
    "GENERATING_VOICEOVER",
    "GENERATING_AUDIO",
    "ASSEMBLING",
    "RENDERING",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class MediaJob:
    job_id: str
    session_id: str = ""
    project_id: str = ""
    job_type: str = "image_gen"  # image_gen | video_gen | script_to_video | video_refine
    title: str = ""
    user_request: str = ""
    plan: dict = field(default_factory=dict)
    stage: str = "QUEUED"
    progress_pct: int = 0
    completed_scenes: int = 0
    total_scenes: int = 0
    output_files: list[str] = field(default_factory=list)
    thumbnail_path: str = ""
    error: str = ""
    cancelled: bool = False
    created_at: str = ""
    updated_at: str = ""


class MediaJobStore:
    """SQLite persistence for background image/video generation jobs."""

    def __init__(self, db_path: str = DEFAULT_STUDIO_DB):
        self.db_path = resolve_studio_db_path(db_path)
        if self.db_path != ":memory:":
            db_dir = os.path.dirname(self.db_path)
            _log.info("Initializing MediaJobStore DB directory: %s", db_dir)
            os.makedirs(db_dir, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS media_jobs (
                    job_id TEXT PRIMARY KEY,
                    session_id TEXT DEFAULT '',
                    project_id TEXT DEFAULT '',
                    job_type TEXT NOT NULL,
                    title TEXT DEFAULT '',
                    user_request TEXT DEFAULT '',
                    plan_json TEXT DEFAULT '{}',
                    stage TEXT DEFAULT 'QUEUED',
                    progress_pct INTEGER DEFAULT 0,
                    completed_scenes INTEGER DEFAULT 0,
                    total_scenes INTEGER DEFAULT 0,
                    output_files_json TEXT DEFAULT '[]',
                    thumbnail_path TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    cancelled INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _row_to_job(self, row: sqlite3.Row) -> MediaJob:
        return MediaJob(
            job_id=row["job_id"],
            session_id=row["session_id"] or "",
            project_id=row["project_id"] or "",
            job_type=row["job_type"],
            title=row["title"] or "",
            user_request=row["user_request"] or "",
            plan=json.loads(row["plan_json"] or "{}"),
            stage=row["stage"] or "QUEUED",
            progress_pct=int(row["progress_pct"] or 0),
            completed_scenes=int(row["completed_scenes"] or 0),
            total_scenes=int(row["total_scenes"] or 0),
            output_files=json.loads(row["output_files_json"] or "[]"),
            thumbnail_path=row["thumbnail_path"] or "",
            error=row["error"] or "",
            cancelled=bool(row["cancelled"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_job(
        self,
        job_type: str,
        user_request: str,
        title: str = "",
        session_id: str = "",
        project_id: str = "",
        plan: dict | None = None,
        total_scenes: int = 0,
    ) -> MediaJob:
        jid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO media_jobs (
                    job_id, session_id, project_id, job_type, title, user_request,
                    plan_json, stage, progress_pct, completed_scenes, total_scenes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'QUEUED', 0, 0, ?, ?, ?)
                """,
                (
                    jid,
                    session_id,
                    project_id,
                    job_type,
                    title or user_request[:48],
                    user_request,
                    json.dumps(plan or {}),
                    total_scenes,
                    now,
                    now,
                ),
            )
        return self.get_job(jid)

    def get_job(self, job_id: str) -> MediaJob | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def list_jobs(self, limit: int = 50, session_id: str | None = None) -> list[MediaJob]:
        with self._connect() as conn:
            if session_id is not None:
                rows = conn.execute(
                    "SELECT * FROM media_jobs WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM media_jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def update_job(self, job_id: str, **fields) -> MediaJob | None:
        allowed = {
            "project_id", "title", "stage", "progress_pct",
            "completed_scenes", "total_scenes", "thumbnail_path", "error",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if "plan" in fields:
            updates["plan_json"] = json.dumps(fields["plan"])
        if "output_files" in fields:
            updates["output_files_json"] = json.dumps(fields["output_files"])
        if "cancelled" in fields:
            updates["cancelled"] = 1 if fields["cancelled"] else 0
        if not updates:
            return self.get_job(job_id)

        updates["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [job_id]
        with self._connect() as conn:
            conn.execute(f"UPDATE media_jobs SET {cols} WHERE job_id = ?", vals)
        return self.get_job(job_id)

    def recover_interrupted_jobs(self) -> list[MediaJob]:
        """Mark any jobs left active across an app restart as FAILED so they can be retried."""
        recovered_ids = []
        now = _now_iso()
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in ACTIVE_JOB_STATES)
            rows = conn.execute(
                f"SELECT job_id FROM media_jobs WHERE stage IN ({placeholders})",
                tuple(ACTIVE_JOB_STATES),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "UPDATE media_jobs SET stage = 'FAILED', error = ?, updated_at = ? WHERE job_id = ?",
                    ("Interrupted by application restart. Click Retry to resume.", now, r["job_id"]),
                )
                recovered_ids.append(r["job_id"])
        return [j for j in (self.get_job(jid) for jid in recovered_ids) if j is not None]
