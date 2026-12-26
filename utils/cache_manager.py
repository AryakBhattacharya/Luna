"""Unified two-tier (in-memory + SQLite) local TTL cache for Luna."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

from utils.logger import get_logger
from utils.paths import app_data_path

_log = get_logger("cache")

_SENTINEL = object()
_default_cache: Optional["CacheManager"] = None
_default_lock = threading.Lock()


def make_cache_key(*parts: Any) -> str:
    """Build a deterministic, fixed-length cache key from arbitrary parts."""
    raw = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class CacheManager:
    """
    Thread-safe two-tier local cache:
      L1: bounded in-memory OrderedDict (sub-millisecond reads)
      L2: SQLite WAL store (persists across app restarts)
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        max_memory_entries: int = 512,
        max_disk_entries: int = 2000,
    ):
        if db_path is None:
            db_path = str(app_data_path("core/state/luna_cache.db"))
        self.db_path = db_path
        self.max_memory_entries = max(16, int(max_memory_entries))
        self.max_disk_entries = max(32, int(max_disk_entries))
        self._lock = threading.RLock()
        self._mem: OrderedDict[tuple[str, str], tuple[Any, float]] = OrderedDict()
        self._hits = 0
        self._misses = 0

        if db_path != ":memory:":
            parent = os.path.dirname(db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            self._mem_conn = None
        else:
            self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)

        self._init_db()

    @contextmanager
    def _connect(self):
        if self._mem_conn is not None:
            with self._mem_conn:
                yield self._mem_conn
            return
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_entries (
                    namespace TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    last_accessed REAL NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (namespace, cache_key)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache_entries(expires_at)"
            )

    def _mem_put(self, compound_key: tuple[str, str], value: Any, expires_at: float) -> None:
        if compound_key in self._mem:
            self._mem.move_to_end(compound_key)
        self._mem[compound_key] = (value, expires_at)
        while len(self._mem) > self.max_memory_entries:
            self._mem.popitem(last=False)

    def get(self, namespace: str, key: str, default: Any = None) -> Any:
        now = time.time()
        compound_key = (namespace, key)

        with self._lock:
            if compound_key in self._mem:
                val, expires_at = self._mem[compound_key]
                if expires_at > now:
                    self._mem.move_to_end(compound_key)
                    self._hits += 1
                    return val
                del self._mem[compound_key]

            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT value_json, expires_at FROM cache_entries "
                        "WHERE namespace = ? AND cache_key = ?",
                        (namespace, key),
                    ).fetchone()
                    if row is None:
                        self._misses += 1
                        return default
                    value_json, expires_at = row
                    if expires_at <= now:
                        conn.execute(
                            "DELETE FROM cache_entries WHERE namespace = ? AND cache_key = ?",
                            (namespace, key),
                        )
                        self._misses += 1
                        return default
                    conn.execute(
                        "UPDATE cache_entries SET last_accessed = ?, hit_count = hit_count + 1 "
                        "WHERE namespace = ? AND cache_key = ?",
                        (now, namespace, key),
                    )
                val = json.loads(value_json)
                self._mem_put(compound_key, val, expires_at)
                self._hits += 1
                return val
            except Exception as exc:
                _log.warning("Cache read error (%s): %s", namespace, exc)
                self._misses += 1
                return default

    def set(self, namespace: str, key: str, value: Any, ttl_seconds: float = 300.0) -> None:
        ttl = max(0.0, float(ttl_seconds))
        if ttl <= 0:
            return
        now = time.time()
        expires_at = now + ttl
        compound_key = (namespace, key)

        try:
            value_json = json.dumps(value, ensure_ascii=False, default=str)
        except Exception as exc:
            _log.warning("Cache serialization failed (%s): %s", namespace, exc)
            return

        with self._lock:
            self._mem_put(compound_key, value, expires_at)
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO cache_entries (
                            namespace, cache_key, value_json, expires_at, created_at, last_accessed, hit_count
                        ) VALUES (?, ?, ?, ?, ?, ?, 0)
                        ON CONFLICT(namespace, cache_key) DO UPDATE SET
                            value_json = excluded.value_json,
                            expires_at = excluded.expires_at,
                            last_accessed = excluded.last_accessed
                        """,
                        (namespace, key, value_json, expires_at, now, now),
                    )
                    self._evict_if_needed(conn, now)
            except Exception as exc:
                _log.warning("Cache write error (%s): %s", namespace, exc)

    def _evict_if_needed(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute("DELETE FROM cache_entries WHERE expires_at <= ?", (now,))
        count_row = conn.execute("SELECT COUNT(*) FROM cache_entries").fetchone()
        total = count_row[0] if count_row else 0
        if total > self.max_disk_entries:
            excess = total - self.max_disk_entries
            conn.execute(
                """
                DELETE FROM cache_entries WHERE rowid IN (
                    SELECT rowid FROM cache_entries
                    ORDER BY last_accessed ASC
                    LIMIT ?
                )
                """,
                (excess,),
            )

    def get_or_set(
        self,
        namespace: str,
        key: str,
        loader: Callable[[], Any],
        ttl_seconds: float = 300.0,
    ) -> Any:
        cached = self.get(namespace, key, default=_SENTINEL)
        if cached is not _SENTINEL:
            return cached
        val = loader()
        if val is not None:
            self.set(namespace, key, val, ttl_seconds=ttl_seconds)
        return val

    def invalidate(self, namespace: str, key: Optional[str] = None) -> int:
        """Invalidate a single key or an entire namespace. Returns removed disk rows."""
        with self._lock:
            if key is not None:
                self._mem.pop((namespace, key), None)
            else:
                for ck in [k for k in self._mem if k[0] == namespace]:
                    del self._mem[ck]

            try:
                with self._connect() as conn:
                    if key is not None:
                        cur = conn.execute(
                            "DELETE FROM cache_entries WHERE namespace = ? AND cache_key = ?",
                            (namespace, key),
                        )
                    else:
                        cur = conn.execute(
                            "DELETE FROM cache_entries WHERE namespace = ?",
                            (namespace,),
                        )
                    return cur.rowcount
            except Exception as exc:
                _log.warning("Cache invalidation error (%s): %s", namespace, exc)
                return 0

    def prune_expired(self) -> int:
        now = time.time()
        with self._lock:
            for ck in [k for k, (_, exp) in self._mem.items() if exp <= now]:
                del self._mem[ck]
            try:
                with self._connect() as conn:
                    cur = conn.execute("DELETE FROM cache_entries WHERE expires_at <= ?", (now,))
                    return cur.rowcount
            except Exception as exc:
                _log.warning("Cache prune error: %s", exc)
                return 0

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()
            self._hits = 0
            self._misses = 0
            try:
                with self._connect() as conn:
                    conn.execute("DELETE FROM cache_entries")
            except Exception as exc:
                _log.warning("Cache clear error: %s", exc)

    def stats(self) -> dict:
        now = time.time()
        with self._lock:
            disk_entries = 0
            namespaces: dict[str, int] = {}
            try:
                with self._connect() as conn:
                    rows = conn.execute(
                        "SELECT namespace, COUNT(*) FROM cache_entries WHERE expires_at > ? GROUP BY namespace",
                        (now,),
                    ).fetchall()
                    for ns, cnt in rows:
                        namespaces[ns] = cnt
                        disk_entries += cnt
            except Exception:
                pass
            return {
                "memory_entries": len(self._mem),
                "disk_entries": disk_entries,
                "hits": self._hits,
                "misses": self._misses,
                "db_path": self.db_path,
                "namespaces": namespaces,
            }


def get_cache() -> CacheManager:
    """Return the process-wide shared CacheManager singleton."""
    global _default_cache
    if _default_cache is None:
        with _default_lock:
            if _default_cache is None:
                _default_cache = CacheManager()
    return _default_cache
