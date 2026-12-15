from contextlib import contextmanager
from datetime import datetime, timezone
import os
import re
import sqlite3
import uuid


def generate_conversation_title(content: str) -> str:
    """Generate a concise, subject-preserving title from the first meaningful user message."""
    raw = " ".join((content or "").strip().split())
    if not raw or raw.startswith("[Attached:"):
        return "New Chat"

    low = raw.lower()
    is_image = any(w in low for w in ("image", "picture", "photo", "portrait", "illustration", "wallpaper"))
    is_video = any(w in low for w in ("video", "animation", "short film", "clip", "movie"))

    cleaned = re.sub(
        r"^(please\s+)?(can you\s+|could you\s+|help me\s+)?"
        r"(create|generate|make|draw|render|produce|show me|explain|debug|write|build)\s+"
        r"(an?\s+|the\s+|my\s+)?",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(photorealistic|realistic|anime|cinematic|watercolor|3d)\s+"
        r"(image|picture|photo|photograph|illustration|video|animation)\s+(of|about|for)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^(image|picture|photo|photograph|illustration|video|animation)\s+(of|about|for)\s+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.strip(" .,!?:;\"'")
    words = [w for w in cleaned.split() if w.lower() not in ("a", "an", "the")][:4]
    subject = " ".join(words).title() if words else raw[:32]

    if is_image and "image" not in subject.lower():
        title = f"{subject} Image Generation"
    elif is_video and "video" not in subject.lower():
        title = f"{subject} Video"
    else:
        title = subject

    return title[:52].strip() or "New Chat"


class MemoryStore:
    """
    SQLite-backed persistent memory for multi-session chat history and user facts.
    """

    def __init__(self, db_path: str = None):
        if db_path is None:
            from utils.paths import app_data_path

            db_path = str(app_data_path("core/state/luna_memory.db"))
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db_path = db_path
        self._mem_conn = (
            sqlite3.connect(":memory:", check_same_thread=False)
            if db_path == ":memory:"
            else None
        )
        self._init_db()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @contextmanager
    def _connect(self):
        if self._mem_conn is not None:
            with self._mem_conn:
                yield self._mem_conn
            return
        conn = sqlite3.connect(self.db_path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    workspace_path TEXT DEFAULT '',
                    model_override TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            sess_cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()]
            if "workspace_path" not in sess_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN workspace_path TEXT DEFAULT ''")
            if "model_override" not in sess_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN model_override TEXT DEFAULT ''")
            if "pinned" not in sess_cols:
                conn.execute("ALTER TABLE sessions ADD COLUMN pinned INTEGER DEFAULT 0")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            # Migrate older DBs missing session_id column
            cols = [r[1] for r in conn.execute("PRAGMA table_info(messages)").fetchall()]
            if "session_id" not in cols:
                conn.execute("ALTER TABLE messages ADD COLUMN session_id TEXT")

            # Group any legacy un-sessioned messages into a "Previous History" session
            null_count = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id IS NULL"
            ).fetchone()[0]
            if null_count > 0:
                legacy_id = "legacy_history"
                now = self._now()
                conn.execute(
                    "INSERT OR IGNORE INTO sessions (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (legacy_id, "Previous History", now, now),
                )
                conn.execute(
                    "UPDATE messages SET session_id = ? WHERE session_id IS NULL",
                    (legacy_id,),
                )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT DEFAULT 'general',
                    source TEXT DEFAULT 'manual',
                    updated_at TEXT NOT NULL
                )
                """
            )
            fact_cols = [r[1] for r in conn.execute("PRAGMA table_info(facts)").fetchall()]
            if "category" not in fact_cols:
                conn.execute("ALTER TABLE facts ADD COLUMN category TEXT DEFAULT 'general'")
            if "source" not in fact_cols:
                conn.execute("ALTER TABLE facts ADD COLUMN source TEXT DEFAULT 'manual'")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_profile (
                    field TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS linked_directories (
                    path TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    added_at TEXT NOT NULL
                )
                """
            )

    def create_session(self, title: str = "New Chat", workspace_path: str = "") -> str:
        sid = uuid.uuid4().hex[:12]
        now = self._now()
        ws = os.path.abspath(os.path.expanduser(workspace_path.strip())) if workspace_path and workspace_path.strip() else ""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, title, workspace_path, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (sid, title, ws, now, now),
            )
        return sid

    def get_session_workspace(self, session_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(workspace_path, '') FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        return row[0] if row else ""

    def set_session_workspace(self, session_id: str, workspace_path: str):
        ws = os.path.abspath(os.path.expanduser(workspace_path.strip())) if workspace_path and workspace_path.strip() else ""
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET workspace_path = ?, updated_at = ? WHERE id = ?",
                (ws, self._now(), session_id),
            )

    def get_session_model(self, session_id: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(model_override, '') FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        return row[0] if row else ""

    def set_session_model(self, session_id: str, model_override: str):
        val = (model_override or "").strip()
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET model_override = ?, updated_at = ? WHERE id = ?",
                (val, self._now(), session_id),
            )

    def list_sessions(self, limit: int = 100) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.updated_at, COALESCE(s.workspace_path, ''), COALESCE(s.pinned, 0)
                FROM sessions s
                WHERE EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id)
                ORDER BY COALESCE(s.pinned, 0) DESC, s.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "id": r[0],
                "title": r[1],
                "updated_at": r[2],
                "workspace_path": r[3],
                "pinned": bool(r[4]),
            }
            for r in rows
        ]

    def set_session_pinned(self, session_id: str, pinned: bool):
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET pinned = ?, updated_at = ? WHERE id = ?",
                (1 if pinned else 0, self._now(), session_id),
            )

    def update_session_title(self, session_id: str, title: str):
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (title[:60], self._now(), session_id),
            )

    def delete_session(self, session_id: str):
        with self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    def add_message(self, role: str, content: str, session_id: str = None):
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, now),
            )
            if session_id:
                row = conn.execute(
                    "SELECT title FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
                if row and row[0] == "New Chat" and role == "user":
                    clean_title = generate_conversation_title(content)
                    conn.execute(
                        "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                        (clean_title, now, session_id),
                    )
                else:
                    conn.execute(
                        "UPDATE sessions SET updated_at = ? WHERE id = ?",
                        (now, session_id),
                    )

    def get_session_messages(self, session_id: str, limit: int = 100):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [{"role": r, "content": c} for r, c in rows]

    def get_recent_messages(self, limit: int = 10, session_id: str = None):
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT role, content FROM messages ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [{"role": r, "content": c} for r, c in reversed(rows)]

    def set_fact(self, key: str, value: str, category: str = "general", source: str = "manual"):
        key = key.strip().lower()
        if not key or not value or not value.strip():
            return
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO facts (key, value, category, source, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    category = excluded.category,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (key, value.strip(), (category or "general").strip().lower(), (source or "manual").strip().lower(), self._now()),
            )

    def delete_fact(self, key: str):
        key = key.strip().lower()
        with self._connect() as conn:
            conn.execute("DELETE FROM facts WHERE key = ?", (key,))

    def get_all_facts(self) -> dict:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM facts ORDER BY key").fetchall()
        return {k: v for k, v in rows}

    def get_facts_detailed(self) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT key, value, COALESCE(category, 'general'), COALESCE(source, 'manual'), updated_at FROM facts ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {"key": r[0], "value": r[1], "category": r[2], "source": r[3], "updated_at": r[4]}
            for r in rows
        ]

    PROFILE_FIELDS = (
        "name",
        "nickname",
        "email",
        "role",
        "response_style",
        "goals",
        "working_hours",
        "custom_instructions",
    )

    def set_profile_field(self, field: str, value: str):
        field = field.strip().lower()
        val = (value or "").strip()
        with self._connect() as conn:
            if not val:
                conn.execute("DELETE FROM user_profile WHERE field = ?", (field,))
            else:
                conn.execute(
                    """
                    INSERT INTO user_profile (field, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(field) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (field, val, self._now()),
                )

    def update_profile(self, fields: dict):
        for k, v in (fields or {}).items():
            self.set_profile_field(k, v)

    def get_profile(self) -> dict:
        profile = {f: "" for f in self.PROFILE_FIELDS}
        with self._connect() as conn:
            rows = conn.execute("SELECT field, value FROM user_profile").fetchall()
        for f, v in rows:
            profile[f] = v
        return profile

    def get_profile_summary(self, max_facts: int = 15) -> str:
        profile = self.get_profile()
        lines = []
        label_map = {
            "name": "Name",
            "nickname": "Nickname",
            "email": "Email",
            "role": "Role/Occupation",
            "response_style": "Preferred Style/Tone",
            "goals": "Key Goals",
            "working_hours": "Working Hours/Timezone",
            "custom_instructions": "Custom Instructions",
        }
        for key, label in label_map.items():
            val = profile.get(key, "").strip()
            if val:
                lines.append(f"- {label}: {val}")

        facts = self.get_facts_detailed()[:max_facts]
        if facts:
            fact_strs = [f"{f['key']}={f['value']}" for f in facts]
            lines.append("- Learned Facts: " + "; ".join(fact_strs))

        if not lines:
            return ""
        return "User Profile & Memory:\n" + "\n".join(lines)

    def add_linked_directory(self, path: str, label: str = ""):
        norm = os.path.abspath(os.path.expanduser(path.strip()))
        lbl = (label or os.path.basename(norm) or norm).strip()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO linked_directories (path, label, added_at)
                VALUES (?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    label = excluded.label,
                    added_at = excluded.added_at
                """,
                (norm, lbl, self._now()),
            )

    def remove_linked_directory(self, path: str):
        norm = os.path.abspath(os.path.expanduser(path.strip()))
        with self._connect() as conn:
            conn.execute("DELETE FROM linked_directories WHERE path = ? OR path = ?", (norm, path.strip()))

    def get_linked_directories(self) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT path, label, added_at FROM linked_directories ORDER BY added_at DESC"
            ).fetchall()
        return [{"path": r[0], "label": r[1], "added_at": r[2]} for r in rows]

    def get_linked_directories_summary(self) -> str:
        dirs = self.get_linked_directories()
        if not dirs:
            return ""
        lines = [f"- {d['label']}: {d['path']}" for d in dirs]
        return "Linked Directories:\n" + "\n".join(lines)
