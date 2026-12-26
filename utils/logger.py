"""Centralized rotating local logging for Luna (dev and standalone builds)."""

from __future__ import annotations

import faulthandler
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import sys
from typing import Optional

from utils.paths import app_data_path, is_frozen

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"\b(AIza[0-9A-Za-z_\-]{20,})\b"),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,})\b"),
    re.compile(
        r"((?:api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?)([^'\"\s,;]+)",
        re.IGNORECASE,
    ),
)

_initialized = False
_crash_log_file = None


def redact_secrets(text: str) -> str:
    """Mask API keys, bearer tokens, and secret values in log strings."""
    if not text:
        return text
    out = text
    out = _SECRET_PATTERNS[0].sub(r"\1***REDACTED***", out)
    out = _SECRET_PATTERNS[1].sub("***REDACTED***", out)
    out = _SECRET_PATTERNS[2].sub("***REDACTED***", out)
    out = _SECRET_PATTERNS[3].sub(r"\1***REDACTED***", out)
    return out


class SecretRedactingFilter(logging.Filter):
    """Logging filter that scrubs sensitive tokens before writing to disk."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = redact_secrets(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class _StreamToLogger:
    """File-like wrapper that forwards stdout/stderr writes into a logger."""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, logger: logging.Logger, level: int):
        self._logger = logger
        self._level = level
        self._buffer = ""

    def write(self, message: str) -> int:
        if not message:
            return 0
        self._buffer += message
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            stripped = line.rstrip()
            if stripped:
                self._logger.log(self._level, stripped)
        return len(message)

    def flush(self) -> None:
        if self._buffer.strip():
            self._logger.log(self._level, self._buffer.strip())
        self._buffer = ""

    def isatty(self) -> bool:
        return False


def get_log_dir() -> Path:
    """Return the writable directory where Luna stores rotating log files."""
    log_dir = app_data_path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def get_log_file_path() -> Path:
    """Return the primary rotating log file path."""
    return get_log_dir() / "luna.log"


def setup_logging(
    level: int = logging.INFO,
    log_path: Optional[Path] = None,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
    capture_stdio: Optional[bool] = None,
) -> logging.Logger:
    """
    Configure Luna's rotating file logger (idempotent).
    Preserves logs across restarts and redacts secrets.
    """
    global _initialized, _crash_log_file

    root_logger = logging.getLogger("luna")
    root_logger.setLevel(level)
    root_logger.propagate = False

    if _initialized and log_path is None:
        return root_logger

    target_path = Path(log_path) if log_path is not None else get_log_file_path()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Clear existing handlers if explicitly reconfiguring with a custom path
    if log_path is not None:
        for h in list(root_logger.handlers):
            root_logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)
    redactor = SecretRedactingFilter()

    file_handler = RotatingFileHandler(
        target_path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    root_logger.addHandler(file_handler)

    if not is_frozen() and sys.stderr is not None and not isinstance(sys.stderr, _StreamToLogger):
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setLevel(logging.WARNING)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(redactor)
        root_logger.addHandler(console_handler)

    if log_path is None:
        _initialized = True

    should_capture = is_frozen() if capture_stdio is None else capture_stdio
    if should_capture:
        if sys.stdout is None or is_frozen():
            sys.stdout = _StreamToLogger(logging.getLogger("luna.stdout"), logging.INFO)
        if sys.stderr is None or is_frozen():
            sys.stderr = _StreamToLogger(logging.getLogger("luna.stderr"), logging.ERROR)

        def _excepthook(exc_type, exc_value, exc_tb):
            if issubclass(exc_type, KeyboardInterrupt):
                return
            root_logger.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_tb))

        sys.excepthook = _excepthook
        try:
            crash_path = target_path.parent / "crash.log"
            _crash_log_file = open(crash_path, "a", encoding="utf-8", buffering=1)
            faulthandler.enable(file=_crash_log_file)
        except Exception:
            pass

    root_logger.info("Luna logging initialized (path=%s, frozen=%s)", target_path, is_frozen())
    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under `luna.*`, initializing logging if needed."""
    if not _initialized:
        setup_logging()
    clean = name if name.startswith("luna") else f"luna.{name}"
    return logging.getLogger(clean)


def tail_logs(lines: int = 200, log_path: Optional[Path] = None) -> str:
    """Return the last N lines from the current log file for troubleshooting."""
    target = Path(log_path) if log_path is not None else get_log_file_path()
    if not target.exists():
        return ""
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        return "".join(all_lines[-max(1, int(lines)):])
    except Exception:
        return ""
