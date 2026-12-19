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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_evidence (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT DEFAULT '',
                    user_quote TEXT NOT NULL,
                    quote_norm TEXT NOT NULL UNIQUE,
                    topic TEXT DEFAULT '',
                    observation TEXT DEFAULT '',
                    confidence REAL DEFAULT 0.8,
                    source TEXT DEFAULT 'reflection',
                    created_at TEXT NOT NULL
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

    def get_filtered_profile_summary(
        self,
        user_input: str = "",
        include_personal_background: bool = False,
        include_relevant_facts: bool = False,
        include_all_facts: bool = False,
        max_facts: int = 15,
    ) -> str:
        """
        Return a relevance-filtered profile summary.
        Silent interaction preferences (style, custom instructions, name/nickname)
        are always available; personal background and learned facts are included
        only when relevant to the current request.
        """
        profile = self.get_profile()
        lines = []
        core_fields = {
            "name": "Name",
            "nickname": "Nickname",
            "response_style": "Preferred Style/Tone (apply silently)",
            "custom_instructions": "Custom Instructions (apply silently)",
        }
        background_fields = {
            "email": "Email",
            "role": "Role/Occupation",
            "goals": "Key Goals",
            "working_hours": "Working Hours/Timezone",
        }
        for key, label in core_fields.items():
            val = profile.get(key, "").strip()
            if val:
                lines.append(f"- {label}: {val}")

        if include_personal_background:
            for key, label in background_fields.items():
                val = profile.get(key, "").strip()
                if val:
                    lines.append(f"- {label}: {val}")

        if include_relevant_facts or include_all_facts:
            facts = self.get_facts_detailed()[:max_facts]
            if facts:
                if include_all_facts or not user_input.strip():
                    selected = facts
                else:
                    q_tokens = set(self._tokenize(user_input))
                    selected = [
                        f for f in facts
                        if len(q_tokens & set(self._tokenize(f"{f['key']} {f['value']}"))) >= 1
                    ]
                if selected:
                    fact_strs = [f"{f['key']}={f['value']}" for f in selected]
                    lines.append("- Relevant Facts: " + "; ".join(fact_strs))

        if not lines:
            return ""
        return "User Profile & Preferences:\n" + "\n".join(lines)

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

    # =========================================
    # Evidence Memory & Hybrid Retrieval
    # =========================================

    @staticmethod
    def _tokenize(text: str) -> list:
        return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) >= 3]

    # Lightweight CPU semantic concept bridge for paraphrase matching without GPU VRAM
    _CONCEPT_MAP = {
        "companion": "assistant_ai",
        "assistant": "assistant_ai",
        "chatbot": "assistant_ai",
        "bot": "assistant_ai",
        "project": "project_work",
        "app": "project_work",
        "application": "project_work",
        "system": "project_work",
        "developing": "building",
        "building": "building",
        "creating": "building",
        "working": "building",
        "voice": "speech_audio",
        "speech": "speech_audio",
        "audio": "speech_audio",
        "tts": "speech_audio",
        "stt": "speech_audio",
        "microphone": "speech_audio",
        "database": "data_storage",
        "sqlite": "data_storage",
        "storage": "data_storage",
        "memory": "recall_memory",
        "remember": "recall_memory",
        "recall": "recall_memory",
        "gpu": "hardware_compute",
        "vram": "hardware_compute",
        "graphics": "hardware_compute",
        "latency": "performance",
        "speed": "performance",
        "fast": "performance",
        "slow": "performance",
    }

    @classmethod
    def _expand_concepts(cls, text: str) -> str:
        tokens = cls._tokenize(text)
        expanded = list(tokens)
        for tok in tokens:
            if tok in cls._CONCEPT_MAP:
                expanded.append(cls._CONCEPT_MAP[tok])
        return " ".join(expanded)

    @classmethod
    def _semantic_similarity(cls, query: str, docs: list) -> list:
        """
        CPU-only semantic similarity using scikit-learn TF-IDF (word + char_wb n-grams)
        over concept-expanded text. Zero GPU VRAM, <5ms latency.
        """
        if not docs:
            return []
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity

            q_exp = cls._expand_concepts(query)
            d_exp = [cls._expand_concepts(d) for d in docs]
            vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            mat = vec.fit_transform([q_exp] + d_exp)
            sims = cosine_similarity(mat[0:1], mat[1:]).flatten()
            return [float(x) for x in sims]
        except Exception:
            q_set = set(cls._expand_concepts(query).split())
            out = []
            for d in docs:
                d_set = set(cls._expand_concepts(d).split())
                denom = max(1.0, (len(q_set) * len(d_set)) ** 0.5)
                out.append(len(q_set & d_set) / denom)
            return out

    @staticmethod
    def _perceived_time(iso_ts: str) -> str:
        try:
            dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - dt
            secs = max(0.0, delta.total_seconds())
            if secs < 3600:
                return "earlier this hour"
            if secs < 86400:
                return "earlier today"
            days = int(secs // 86400)
            if days == 1:
                return "yesterday"
            if days < 7:
                return f"{days} days ago"
            weeks = days // 7
            if weeks == 1:
                return "last week"
            if weeks < 5:
                return f"{weeks} weeks ago"
            return "a while ago"
        except Exception:
            return "previously"

    def add_memory_evidence(
        self,
        session_id: str,
        user_quote: str,
        topic: str = "",
        observation: str = "",
        confidence: float = 0.8,
        source: str = "reflection",
    ) -> bool:
        """
        Store a verbatim user quote as durable evidence with duplicate detection.
        Returns True if inserted/updated, False if skipped.
        """
        quote = " ".join((user_quote or "").strip().split())
        if len(quote) < 6:
            return False
        norm = re.sub(r"[^a-z0-9 ]+", "", quote.lower()).strip()
        if not norm:
            return False
        conf = max(0.0, min(1.0, float(confidence)))
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_evidence (session_id, user_quote, quote_norm, topic, observation, confidence, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(quote_norm) DO UPDATE SET
                    confidence = MAX(memory_evidence.confidence, excluded.confidence),
                    topic = CASE WHEN excluded.topic != '' THEN excluded.topic ELSE memory_evidence.topic END,
                    observation = CASE WHEN excluded.observation != '' THEN excluded.observation ELSE memory_evidence.observation END
                """,
                (session_id or "", quote[:500], norm[:240], (topic or "")[:120], (observation or "")[:300], conf, source, now),
            )
        return True

    def list_memory_evidence(self, limit: int = 50) -> list:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, session_id, user_quote, topic, observation, confidence, source, created_at "
                "FROM memory_evidence ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r[0],
                "session_id": r[1],
                "user_quote": r[2],
                "topic": r[3],
                "observation": r[4],
                "confidence": r[5],
                "source": r[6],
                "created_at": r[7],
            }
            for r in rows
        ]

    def retrieve_relevant_memories(
        self,
        query: str,
        session_id: str = None,
        limit: int = 5,
        min_score: float = 0.22,
    ) -> str:
        """
        Hybrid retrieval:
        User Message -> Fast Lexical/BM25 -> CPU Semantic Similarity -> Hybrid Ranking
        (lexical + semantic + recency + confidence).
        """
        q_tokens = set(self._tokenize(query))
        if not q_tokens:
            return ""

        raw_items = []
        with self._connect() as conn:
            ev_rows = conn.execute(
                "SELECT user_quote, topic, observation, confidence, created_at FROM memory_evidence ORDER BY id DESC LIMIT 200"
            ).fetchall()
            for quote, topic, obs, conf, ts in ev_rows:
                raw_items.append({
                    "doc": f"{quote} {topic} {obs}",
                    "ts": ts,
                    "conf": float(conf or 0.8),
                    "is_evidence": True,
                    "line": f"[{self._perceived_time(ts)}] User said: \"{quote}\"" + (f" (topic: {topic})" if topic else ""),
                })

            msg_rows = conn.execute(
                "SELECT id, session_id, content, created_at FROM messages WHERE role = 'user' ORDER BY id DESC LIMIT 250"
            ).fetchall()
            skipped_current = 0
            for _mid, m_sid, content, ts in msg_rows:
                if session_id and m_sid == session_id and skipped_current < 8:
                    skipped_current += 1
                    continue
                snippet = " ".join((content or "").split())[:220]
                raw_items.append({
                    "doc": content or "",
                    "ts": ts,
                    "conf": 0.7,
                    "is_evidence": False,
                    "line": f"[{self._perceived_time(ts)}] Earlier mention: \"{snippet}\"",
                })

        if not raw_items:
            return ""

        docs = [it["doc"] for it in raw_items]
        sem_scores = self._semantic_similarity(query, docs)

        candidates = []
        now_dt = datetime.now(timezone.utc)
        for idx, it in enumerate(raw_items):
            doc_tokens = set(self._tokenize(it["doc"]))
            overlap = len(q_tokens & doc_tokens)
            bm25_like = (overlap / max(1.0, len(q_tokens) ** 0.5)) * (0.85 if it["is_evidence"] else 0.65)
            sem = sem_scores[idx] if idx < len(sem_scores) else 0.0

            # Recency decay bonus (0.0 .. 0.15)
            recency_bonus = 0.05
            try:
                dt = datetime.fromisoformat(str(it["ts"]).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_days = max(0.0, (now_dt - dt).total_seconds() / 86400.0)
                recency_bonus = 0.15 / (1.0 + age_days * 0.2)
            except Exception:
                pass

            hybrid_score = (0.45 * bm25_like) + (0.45 * sem) + (0.10 * it["conf"]) + recency_bonus
            if overlap > 0 or sem >= 0.14:
                candidates.append((hybrid_score, it["line"]))

        if not candidates:
            return ""

        candidates.sort(key=lambda x: x[0], reverse=True)
        seen_texts = set()
        selected = []
        for score, line in candidates:
            if score < min_score:
                continue
            key = line.lower()[:80]
            if key in seen_texts:
                continue
            seen_texts.add(key)
            selected.append(f"- {line}")
            if len(selected) >= limit:
                break

        if not selected:
            return ""
        return "Relevant Conversational Memories:\n" + "\n".join(selected)
