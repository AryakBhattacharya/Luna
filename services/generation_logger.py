"""Persistent SQLite logging and request-debug inspection for media generations."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
import os
import sqlite3
import uuid

from services.video_studio_store import DEFAULT_STUDIO_DB, resolve_studio_db_path
from utils.logger import get_logger

_log = get_logger("generation_logger")

_SECRET_KEYS = ("api_key", "token", "authorization", "secret", "password")


def sanitize_payload(obj):
    """Recursively redact any sensitive keys before persisting request payloads."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(sk in str(k).lower() for sk in _SECRET_KEYS):
                out[k] = "***REDACTED***"
            else:
                out[k] = sanitize_payload(v)
        return out
    if isinstance(obj, list):
        return [sanitize_payload(item) for item in obj]
    return obj


@dataclass
class GenerationLogEntry:
    log_id: str
    job_id: str = ""
    session_id: str = ""
    media_type: str = "image"
    original_prompt: str = ""
    processed_prompt: str = ""
    prompt_mode: str = "Direct"
    requested_style: str = ""
    applied_style: str = ""
    creative_template: str = "none"
    provider: str = "comfyui"
    model: str = ""
    pipeline: str = ""
    negative_prompt: str = ""
    seed: int = 0
    parameters: dict = None
    references: list = None
    request_payload: dict = None
    output_paths: list = None
    status: str = "completed"
    error: str = ""
    created_at: str = ""


class GenerationLogger:
    """SQLite store for full generation provenance and request debugging."""

    def __init__(self, db_path: str = DEFAULT_STUDIO_DB):
        self.db_path = resolve_studio_db_path(db_path)
        if self.db_path != ":memory:":
            db_dir = os.path.dirname(self.db_path)
            _log.info("Initializing GenerationLogger DB directory: %s", db_dir)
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
                CREATE TABLE IF NOT EXISTS generation_logs (
                    log_id TEXT PRIMARY KEY,
                    job_id TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    media_type TEXT DEFAULT 'image',
                    original_prompt TEXT DEFAULT '',
                    processed_prompt TEXT DEFAULT '',
                    prompt_mode TEXT DEFAULT 'Direct',
                    requested_style TEXT DEFAULT '',
                    applied_style TEXT DEFAULT '',
                    creative_template TEXT DEFAULT 'none',
                    provider TEXT DEFAULT 'comfyui',
                    model TEXT DEFAULT '',
                    pipeline TEXT DEFAULT '',
                    negative_prompt TEXT DEFAULT '',
                    seed INTEGER DEFAULT 0,
                    parameters_json TEXT DEFAULT '{}',
                    references_json TEXT DEFAULT '[]',
                    request_payload_json TEXT DEFAULT '{}',
                    output_paths_json TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'completed',
                    error TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )

    def log_generation(self, entry: GenerationLogEntry) -> str:
        log_id = entry.log_id or f"glog_{uuid.uuid4().hex[:10]}"
        now = entry.created_at or datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO generation_logs (
                    log_id, job_id, session_id, media_type,
                    original_prompt, processed_prompt, prompt_mode,
                    requested_style, applied_style, creative_template,
                    provider, model, pipeline, negative_prompt, seed,
                    parameters_json, references_json, request_payload_json,
                    output_paths_json, status, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    entry.job_id,
                    entry.session_id,
                    entry.media_type,
                    entry.original_prompt,
                    entry.processed_prompt,
                    entry.prompt_mode,
                    entry.requested_style,
                    entry.applied_style,
                    entry.creative_template,
                    entry.provider,
                    entry.model,
                    entry.pipeline,
                    entry.negative_prompt,
                    int(entry.seed or 0),
                    json.dumps(entry.parameters or {}),
                    json.dumps(entry.references or []),
                    json.dumps(sanitize_payload(entry.request_payload or {})),
                    json.dumps(entry.output_paths or []),
                    entry.status,
                    entry.error,
                    now,
                ),
            )
        return log_id

    def list_logs(self, limit: int = 50, media_type: str = "") -> list[GenerationLogEntry]:
        with self._connect() as conn:
            if media_type:
                rows = conn.execute(
                    "SELECT * FROM generation_logs WHERE media_type = ? ORDER BY created_at DESC LIMIT ?",
                    (media_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM generation_logs ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> GenerationLogEntry:
        return GenerationLogEntry(
            log_id=row["log_id"],
            job_id=row["job_id"] or "",
            session_id=row["session_id"] or "",
            media_type=row["media_type"] or "image",
            original_prompt=row["original_prompt"] or "",
            processed_prompt=row["processed_prompt"] or "",
            prompt_mode=row["prompt_mode"] or "Direct",
            requested_style=row["requested_style"] or "",
            applied_style=row["applied_style"] or "",
            creative_template=row["creative_template"] or "none",
            provider=row["provider"] or "comfyui",
            model=row["model"] or "",
            pipeline=row["pipeline"] or "",
            negative_prompt=row["negative_prompt"] or "",
            seed=int(row["seed"] or 0),
            parameters=json.loads(row["parameters_json"] or "{}"),
            references=json.loads(row["references_json"] or "[]"),
            request_payload=json.loads(row["request_payload_json"] or "{}"),
            output_paths=json.loads(row["output_paths_json"] or "[]"),
            status=row["status"] or "",
            error=row["error"] or "",
            created_at=row["created_at"] or "",
        )
