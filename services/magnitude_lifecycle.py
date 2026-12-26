"""Lifecycle manager for tying `magnitude serve` to Luna's process lifetime."""

import atexit
import os
from pathlib import Path
import shutil
import subprocess
import sys

import httpx

from utils.logger import get_logger

_log = get_logger("magnitude")
_MAGNITUDE_HEALTH_URL = "http://127.0.0.1:10100/inference/v1/models"
_proc: subprocess.Popen | None = None
_atexit_registered = False


def find_magnitude_exe() -> str | None:
    """Locate the `magnitude` executable: bundled runtime first, then PATH/standard folders."""
    from utils.paths import is_frozen, resource_path

    bundled_candidates: list[Path] = []
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        bundled_candidates.append(exe_dir / "runtime" / "magnitude" / "magnitude.exe")
    bundled_candidates.append(resource_path("runtime/magnitude/magnitude.exe"))
    for path in bundled_candidates:
        if path.is_file():
            return str(path)

    on_path = shutil.which("magnitude")
    if on_path:
        return on_path

    candidates: list[Path] = [
        Path.home() / ".magnitude" / "bin" / "magnitude.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Magnitude CLI" / "magnitude.exe",
    ]
    cli_dir = Path.home() / ".magnitude" / "cli"
    if cli_dir.is_dir():
        for exe in sorted(cli_dir.glob("*/magnitude.exe"), reverse=True):
            candidates.append(exe)

    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def is_magnitude_running(timeout: float = 0.5) -> bool:
    """Return True if the Magnitude inference server is already reachable."""
    try:
        resp = httpx.get(_MAGNITUDE_HEALTH_URL, timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False


def ensure_magnitude_running() -> bool:
    """Start `magnitude serve` in the background if it is not already running."""
    global _proc, _atexit_registered

    if _proc is not None and _proc.poll() is None:
        return True
    if is_magnitude_running():
        return True

    exe = find_magnitude_exe()
    if not exe:
        _log.info("Magnitude CLI not found; skipping auto-start.")
        return False

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )

    try:
        _proc = subprocess.Popen([exe, "serve"], **kwargs)
        if not _atexit_registered:
            atexit.register(stop_magnitude_service)
            _atexit_registered = True
        _log.info("Started `magnitude serve` (PID %s).", _proc.pid)
        return True
    except Exception as exc:
        _log.error("Failed to start `magnitude serve`: %s", exc)
        _proc = None
        return False


def stop_magnitude_service() -> None:
    """Stop the `magnitude serve` process started by Luna, if still running."""
    global _proc
    proc = _proc
    _proc = None
    if proc is None or proc.poll() is not None:
        return

    try:
        if sys.platform == "win32":
            # Kill the process tree so child inference workers do not linger.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=5,
            )
        else:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
