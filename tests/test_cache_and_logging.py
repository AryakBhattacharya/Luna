import logging
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from utils.cache_manager import CacheManager, make_cache_key
from utils.logger import redact_secrets, setup_logging, tail_logs


class TestLocalLogging(unittest.TestCase):
    def test_redact_secrets(self):
        self.assertEqual(
            redact_secrets("Authorization: Bearer sk-abc123456789012345"),
            "Authorization: Bearer ***REDACTED***",
        )
        self.assertEqual(
            redact_secrets("key=AIzaSyDummyKey1234567890123456"),
            "key=***REDACTED***",
        )
        self.assertEqual(
            redact_secrets("api_key: 'my_secret_value'"),
            "api_key: '***REDACTED***'",
        )

    def test_rotating_file_logger_and_tail(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "luna.log"
            logger = setup_logging(level=logging.INFO, log_path=log_path, max_bytes=1024, backup_count=2, capture_stdio=False)
            logger.info("hello standalone luna")
            logger.warning("Bearer secret-token-12345")
            for h in logger.handlers:
                h.flush()

            content = tail_logs(lines=20, log_path=log_path)
            self.assertIn("hello standalone luna", content)
            self.assertIn("Bearer ***REDACTED***", content)
            self.assertNotIn("secret-token-12345", content)

            # Close handlers before TemporaryDirectory cleanup on Windows
            for h in list(logger.handlers):
                logger.removeHandler(h)
                h.close()

    def test_frozen_stdio_capture_no_recursion(self):
        import sys
        import utils.logger as logger_mod

        orig_stdout, orig_stderr = sys.stdout, sys.stderr
        orig_init = logger_mod._initialized
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "luna.log"
            try:
                logger_mod._initialized = False
                with patch("utils.logger.is_frozen", return_value=True):
                    logger = setup_logging(
                        level=logging.INFO,
                        log_path=log_path,
                        capture_stdio=True,
                    )
                    print("frozen stdout test")
                    for h in logger.handlers:
                        h.flush()
                    content = tail_logs(lines=20, log_path=log_path)
                    self.assertIn("frozen stdout test", content)
            finally:
                sys.stdout, sys.stderr = orig_stdout, orig_stderr
                logger_mod._initialized = orig_init
                if logger_mod._crash_log_file is not None:
                    logger_mod._crash_log_file.close()
                    logger_mod._crash_log_file = None
                for h in list(logging.getLogger("luna").handlers):
                    logging.getLogger("luna").removeHandler(h)
                    h.close()


class TestCacheManager(unittest.TestCase):
    def test_memory_and_disk_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "cache.db")
            c1 = CacheManager(db_path=db_path)
            c1.set("location", "current", {"city": "Pune"}, ttl_seconds=60)
            self.assertEqual(c1.get("location", "current"), {"city": "Pune"})

            # New instance simulates app restart -> should read from SQLite L2
            c2 = CacheManager(db_path=db_path)
            self.assertEqual(c2.get("location", "current"), {"city": "Pune"})

    def test_ttl_expiration_and_invalidation(self):
        c = CacheManager(db_path=":memory:")
        c.set("web_search", "q1", [{"title": "A"}], ttl_seconds=0.05)
        self.assertEqual(c.get("web_search", "q1"), [{"title": "A"}])
        time.sleep(0.08)
        self.assertIsNone(c.get("web_search", "q1"))

        c.set("google_calendar", "k1", "events", ttl_seconds=60)
        c.set("google_calendar", "k2", "events2", ttl_seconds=60)
        removed = c.invalidate("google_calendar")
        self.assertEqual(removed, 2)
        self.assertIsNone(c.get("google_calendar", "k1"))
        self.assertIsNone(c.get("google_calendar", "k2"))

    def test_get_or_set_and_eviction(self):
        c = CacheManager(db_path=":memory:", max_memory_entries=16, max_disk_entries=32)
        calls = 0

        def loader():
            nonlocal calls
            calls += 1
            return {"ok": True}

        self.assertEqual(c.get_or_set("ns", make_cache_key("a", 1), loader, ttl_seconds=60), {"ok": True})
        self.assertEqual(c.get_or_set("ns", make_cache_key("a", 1), loader, ttl_seconds=60), {"ok": True})
        self.assertEqual(calls, 1)

        for i in range(40):
            c.set("bulk", f"k{i}", i, ttl_seconds=60)
        stats = c.stats()
        self.assertLessEqual(stats["disk_entries"], 32)
        self.assertLessEqual(stats["memory_entries"], 16)

    def test_location_uses_cache(self):
        import utils.location as loc

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "cache.db")
            test_cache = CacheManager(db_path=db_path)
            loc._cached_location = None

            class _Resp:
                def json(self):
                    return {"status": "success", "city": "Tokyo", "regionName": "Tokyo", "country": "Japan", "timezone": "Asia/Tokyo"}

            with patch("utils.location.get_cache", return_value=test_cache), \
                 patch("utils.location.httpx.get", return_value=_Resp()) as mock_get:
                first = loc.get_current_location()
                self.assertEqual(first["city"], "Tokyo")
                self.assertEqual(mock_get.call_count, 1)

                # Reset in-memory global to verify disk cache prevents second cloud call
                loc._cached_location = None
                second = loc.get_current_location()
                self.assertEqual(second["city"], "Tokyo")
                self.assertEqual(mock_get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
