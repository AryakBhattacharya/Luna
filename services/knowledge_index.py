"""Local Hybrid Knowledge Indexer & Retriever (SQLite FTS5 + scikit-learn TF-IDF)."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
from typing import Dict, List, Optional

from services.document_parser import (
    MAX_INDEXABLE_BYTES,
    is_supported_document,
    parse_document,
)
from utils.memory_store import MemoryStore


_SKIP_DIRS = {
    ".git", ".hg", ".svn", "venv", ".venv", "env", "__pycache__",
    "node_modules", "build", "dist", ".pytest_cache", ".mypy_cache",
}


@dataclass
class KnowledgeHit:
    title: str
    source_type: str
    path: str
    content: str
    metadata: Dict[str, object] = field(default_factory=dict)
    score: float = 0.0

    def citation_label(self) -> str:
        loc = []
        if "page" in self.metadata:
            loc.append(f"p.{self.metadata['page']}")
        if "sheet" in self.metadata:
            loc.append(f"sheet:{self.metadata['sheet']}")
        if "slide" in self.metadata:
            loc.append(f"slide {self.metadata['slide']}")
        suffix = f" ({', '.join(loc)})" if loc else ""
        return f"{self.title}{suffix}"


def chunk_text(text: str, chunk_size: int = 650, overlap: int = 100) -> List[str]:
    """Split text into overlapping character chunks, preferring paragraph/line boundaries."""
    raw = (text or "").strip()
    if not raw:
        return []
    if len(raw) <= chunk_size:
        return [raw]

    chunks: List[str] = []
    start = 0
    n = len(raw)
    step = max(100, chunk_size - overlap)

    while start < n:
        end = min(n, start + chunk_size)
        if end < n:
            split_at = max(
                raw.rfind("\n\n", start + step // 2, end),
                raw.rfind("\n", start + step // 2, end),
                raw.rfind(". ", start + step // 2, end),
            )
            if split_at > start:
                end = split_at + 1
        piece = raw[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(start + 1, end - overlap)

    return chunks


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(65536)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


class KnowledgeIndexer:
    """Incrementally indexes local documents, linked folders, and past chat sessions."""

    def __init__(self, memory_store: MemoryStore):
        self.memory_store = memory_store

    def index_file(self, path: str, source_type: str = "document", force: bool = False) -> dict:
        abs_path = os.path.abspath(os.path.expanduser(path))
        source_key = f"file:{abs_path.lower()}"
        title = os.path.basename(abs_path)

        if not os.path.exists(abs_path) or not os.path.isfile(abs_path):
            doc_id = self.memory_store.upsert_knowledge_document(
                source_key=source_key,
                source_type=source_type,
                title=title,
                path=abs_path,
                status="error",
                error="File not found.",
            )
            return {"doc_id": doc_id, "status": "error", "chunks": 0, "error": "File not found."}

        stat = os.stat(abs_path)
        if stat.st_size > MAX_INDEXABLE_BYTES:
            return {"doc_id": "", "status": "skipped", "chunks": 0, "error": "Exceeds size limit."}

        existing = self.memory_store.get_knowledge_document_by_key(source_key)
        if not force and existing and existing.get("status") == "indexed":
            if abs(float(existing.get("mtime", 0.0)) - stat.st_mtime) < 1e-3:
                return {"doc_id": existing["id"], "status": "unchanged", "chunks": existing["chunk_count"]}

        fhash = _file_sha256(abs_path)
        if not force and existing and existing.get("file_hash") == fhash and existing.get("status") == "indexed":
            return {"doc_id": existing["id"], "status": "unchanged", "chunks": existing["chunk_count"]}

        parsed = parse_document(abs_path)
        if parsed.error and not parsed.sections:
            doc_id = self.memory_store.upsert_knowledge_document(
                source_key=source_key,
                source_type=source_type,
                title=title,
                path=abs_path,
                file_hash=fhash,
                mtime=stat.st_mtime,
                status="error",
                error=parsed.error,
            )
            return {"doc_id": doc_id, "status": "error", "chunks": 0, "error": parsed.error}

        chunks = []
        for sec in parsed.sections:
            for piece in chunk_text(sec.text):
                chunks.append({"content": piece, "metadata": dict(sec.metadata)})

        doc_id = self.memory_store.upsert_knowledge_document(
            source_key=source_key,
            source_type=source_type,
            title=title,
            path=abs_path,
            file_hash=fhash,
            mtime=stat.st_mtime,
            status="indexed",
            error="",
        )
        count = self.memory_store.replace_knowledge_chunks(doc_id, chunks)
        return {"doc_id": doc_id, "status": "indexed", "chunks": count}

    def index_directory(self, dir_path: str, max_files: int = 200, force: bool = False) -> dict:
        root = os.path.abspath(os.path.expanduser(dir_path))
        if not os.path.isdir(root):
            return {"indexed": 0, "unchanged": 0, "errors": 0}

        stats = {"indexed": 0, "unchanged": 0, "errors": 0}
        seen = 0
        for current_root, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
            for fname in files:
                if seen >= max_files:
                    return stats
                fpath = os.path.join(current_root, fname)
                if not is_supported_document(fpath):
                    continue
                seen += 1
                res = self.index_file(fpath, source_type="folder_file", force=force)
                st = res.get("status")
                if st == "indexed":
                    stats["indexed"] += 1
                elif st == "unchanged":
                    stats["unchanged"] += 1
                elif st == "error":
                    stats["errors"] += 1
        return stats

    def index_linked_directories(self, force: bool = False) -> dict:
        total = {"indexed": 0, "unchanged": 0, "errors": 0}
        for d in self.memory_store.get_linked_directories():
            res = self.index_directory(d["path"], force=force)
            for k in total:
                total[k] += res[k]
        return total

    def index_chat_sessions(self, exclude_session_id: Optional[str] = None, limit: int = 50) -> int:
        indexed_count = 0
        for sess in self.memory_store.list_sessions(limit=limit):
            sid = sess["id"]
            if exclude_session_id and sid == exclude_session_id:
                continue
            msgs = self.memory_store.get_session_messages(sid, limit=200)
            if not msgs:
                continue

            transcript_lines = []
            for m in msgs:
                role = "User" if m["role"] == "user" else "Luna"
                transcript_lines.append(f"{role}: {m['content']}")
            transcript = "\n".join(transcript_lines)
            content_hash = hashlib.sha256(transcript.encode("utf-8", errors="ignore")).hexdigest()

            source_key = f"chat:{sid}"
            existing = self.memory_store.get_knowledge_document_by_key(source_key)
            if existing and existing.get("file_hash") == content_hash:
                continue

            title = f"Chat: {sess.get('title') or sid}"
            doc_id = self.memory_store.upsert_knowledge_document(
                source_key=source_key,
                source_type="chat",
                title=title,
                path="",
                file_hash=content_hash,
                mtime=0.0,
                status="indexed",
            )
            chunks = [
                {"content": piece, "metadata": {"session_id": sid, "updated_at": sess.get("updated_at", "")}}
                for piece in chunk_text(transcript, chunk_size=700, overlap=100)
            ]
            self.memory_store.replace_knowledge_chunks(doc_id, chunks)
            indexed_count += 1
        return indexed_count


class KnowledgeRetriever:
    """Hybrid FTS5 + scikit-learn TF-IDF retriever over indexed documents and chats."""

    def __init__(self, memory_store: MemoryStore):
        self.memory_store = memory_store

    @staticmethod
    def _scope_to_types(scope: str) -> Optional[List[str]]:
        s = (scope or "all").lower().strip()
        if s in ("documents", "docs", "files"):
            return ["document", "folder_file"]
        if s in ("chats", "chat", "sessions"):
            return ["chat"]
        return None

    @staticmethod
    def _tfidf_scores(query: str, docs: List[str]) -> List[float]:
        if not docs or not (query or "").strip():
            return [0.0] * len(docs)
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.metrics.pairwise import cosine_similarity

            vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), max_features=4096)
            mat = vec.fit_transform([query] + docs)
            sims = cosine_similarity(mat[0:1], mat[1:]).flatten()
            return [float(max(0.0, s)) for s in sims]
        except Exception:
            q_words = set((query or "").lower().split())
            out = []
            for d in docs:
                d_words = set((d or "").lower().split())
                out.append(len(q_words & d_words) / max(1, len(q_words)))
            return out

    def search(
        self,
        query: str,
        scope: str = "all",
        top_k: int = 5,
        min_score: float = 0.06,
    ) -> List[KnowledgeHit]:
        q = (query or "").strip()
        if not q:
            return []

        source_types = self._scope_to_types(scope)
        candidates = self.memory_store.search_knowledge_fts(q, source_types=source_types, limit=40)

        if len(candidates) < 5:
            existing_ids = {c["chunk_id"] for c in candidates}
            for extra in self.memory_store.get_all_knowledge_chunks(source_types=source_types, limit=400):
                if extra["chunk_id"] not in existing_ids:
                    candidates.append(extra)
                    existing_ids.add(extra["chunk_id"])

        if not candidates:
            return []

        docs = [f"{c['title']}\n{c['content']}" for c in candidates]
        tfidf = self._tfidf_scores(q, docs)

        scored: List[KnowledgeHit] = []
        for idx, c in enumerate(candidates):
            # SQLite bm25() returns negative values where more-negative = better match
            raw_bm25 = float(c.get("fts_rank", 0.0))
            bm25_norm = min(1.0, max(0.0, -raw_bm25 / 12.0)) if raw_bm25 < 0 else 0.0
            sem = tfidf[idx] if idx < len(tfidf) else 0.0
            combined = (0.45 * bm25_norm) + (0.55 * sem)
            if combined < min_score:
                continue
            scored.append(
                KnowledgeHit(
                    title=c["title"],
                    source_type=c["source_type"],
                    path=c["path"],
                    content=c["content"],
                    metadata=c.get("metadata") or {},
                    score=round(combined, 4),
                )
            )

        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[: max(1, int(top_k))]

    @staticmethod
    def format_hits(hits: List[KnowledgeHit]) -> str:
        if not hits:
            return "No matching knowledge excerpts found."
        lines = []
        for i, h in enumerate(hits, start=1):
            snippet = " ".join(h.content.split())
            if len(snippet) > 450:
                snippet = snippet[:447] + "..."
            lines.append(f"{i}. [{h.citation_label()}] (score={h.score:.2f})\n   {snippet}")
        return "\n".join(lines)
