"""Portable model storage, integrity-checked downloads, and Magnitude model management."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Optional

import httpx

from utils.logger import get_logger
from utils.paths import app_data_path, get_config_path

_log = get_logger("model_manager")

KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
)
KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
)
HUIHUI_9B_MODEL_ID = (
    "hf:mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF/Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf"
)


def get_models_root() -> Path:
    """
    Return the managed root directory for downloaded models.
    Defaults to %LOCALAPPDATA%\\Luna\\models (or <repo>/models in dev unless overridden).
    """
    env_dir = os.environ.get("LUNA_MODELS_DIR", "").strip()
    if env_dir:
        root = Path(env_dir)
        root.mkdir(parents=True, exist_ok=True)
        return root

    cfg_path = get_config_path("config/model_paths.json")
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            custom = str(data.get("models_root", "") or "").strip()
            if custom:
                root = Path(custom)
                root.mkdir(parents=True, exist_ok=True)
                return root
        except Exception:
            pass

    root = app_data_path("models")
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_kokoro_dir() -> Path:
    env_dir = os.environ.get("LUNA_KOKORO_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
    # Reuse developer's existing F:\Luna Models\Kokoro if present to avoid duplication
    legacy_f = Path(r"F:\Luna Models\Kokoro")
    if (legacy_f / "kokoro-v1.0.onnx").is_file() and (legacy_f / "voices-v1.0.bin").is_file():
        return legacy_f
    p = get_models_root() / "kokoro"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_xtts_dir() -> Path:
    env_dir = os.environ.get("TTS_HOME", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
    p = get_models_root() / "xtts"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_magnitude_models_dir() -> Path:
    p = get_models_root() / "magnitude"
    p.mkdir(parents=True, exist_ok=True)
    return p


def check_disk_space(target_dir: Path, required_bytes: int) -> tuple[bool, int]:
    """Return (has_enough_space, free_bytes)."""
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(str(target_dir))
    return usage.free >= required_bytes, int(usage.free)


def compute_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def download_file_atomic(
    url: str,
    dest: Path,
    expected_sha256: str = "",
    min_bytes: int = 1024,
    max_retries: int = 3,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> Path:
    """
    Download a file with resume support (.part), retries, disk-space check,
    optional SHA-256 verification, and atomic replacement.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        if not expected_sha256 or compute_sha256(dest).lower() == expected_sha256.lower():
            return dest

    part = dest.with_suffix(dest.suffix + ".part")
    last_err: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            existing = part.stat().st_size if part.is_file() else 0
            headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
            with httpx.stream("GET", url, headers=headers, timeout=60.0, follow_redirects=True) as resp:
                if resp.status_code == 416:
                    # Existing partial file may be stale or complete
                    part.unlink(missing_ok=True)
                    existing = 0
                    continue
                resp.raise_for_status()
                is_resume = resp.status_code == 206
                if not is_resume and existing > 0:
                    existing = 0
                content_len = int(resp.headers.get("content-length") or 0)
                total = (existing + content_len) if content_len > 0 else 0
                if total > 0:
                    ok_space, free_bytes = check_disk_space(dest.parent, total + 50 * 1024 * 1024)
                    if not ok_space:
                        raise RuntimeError(
                            f"Insufficient disk space in {dest.parent}: "
                            f"need {(total / (1024**2)):.1f} MB, have {(free_bytes / (1024**2)):.1f} MB."
                        )

                mode = "ab" if is_resume else "wb"
                downloaded = existing
                with open(part, mode) as fh:
                    for chunk in resp.iter_bytes(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if on_progress:
                            on_progress(downloaded, total, f"Downloading {dest.name}...")

            if not part.is_file() or part.stat().st_size < min_bytes:
                raise RuntimeError(f"Downloaded file {dest.name} is unexpectedly small or empty.")

            if expected_sha256:
                actual = compute_sha256(part)
                if actual.lower() != expected_sha256.lower():
                    part.unlink(missing_ok=True)
                    raise RuntimeError(
                        f"SHA-256 mismatch for {dest.name}: expected {expected_sha256}, got {actual}"
                    )

            os.replace(str(part), str(dest))
            _log.info("Downloaded %s (%d bytes)", dest, dest.stat().st_size)
            return dest
        except Exception as exc:
            last_err = exc
            _log.warning("Download attempt %d/%d failed for %s: %s", attempt, max_retries, dest.name, exc)
            if attempt < max_retries:
                time.sleep(1.5 * attempt)

    raise RuntimeError(f"Failed to download {dest.name} after {max_retries} attempts: {last_err}")


def resolve_existing_xtts_dir() -> Optional[Path]:
    """Locate an existing valid XTTS v2 model directory without triggering a download."""
    candidates: list[Path] = []
    tts_home = os.environ.get("TTS_HOME", "").strip()
    if tts_home:
        candidates.append(Path(tts_home) / "tts_models--multilingual--multi-dataset--xtts_v2")
        candidates.append(Path(tts_home) / "tts" / "tts_models--multilingual--multi-dataset--xtts_v2")
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "Luna" / "models" / "xtts" / "tts_models--multilingual--multi-dataset--xtts_v2")
        candidates.append(Path(local_app) / "Luna" / "models" / "xtts" / "tts" / "tts_models--multilingual--multi-dataset--xtts_v2")
        candidates.append(Path(local_app) / "tts" / "tts_models--multilingual--multi-dataset--xtts_v2")
    candidates.append(Path.home() / ".local" / "share" / "tts" / "tts_models--multilingual--multi-dataset--xtts_v2")

    # Check Hugging Face Hub cache (used by coqui-tts 0.28.0)
    hf_home = Path(os.environ.get("HF_HOME", "").strip() or (Path.home() / ".cache" / "huggingface"))
    hf_snapshots = hf_home / "hub" / "models--tts-hub--XTTS-v2" / "snapshots"
    if hf_snapshots.is_dir():
        for snap in sorted(hf_snapshots.iterdir(), reverse=True):
            if snap.is_dir():
                candidates.append(snap)

    for d in candidates:
        if d.is_dir() and (d / "model.pth").is_file() and (d / "config.json").is_file():
            return d
    return None


def ensure_xtts_model(
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> Path:
    """
    Ensure XTTS v2 model files exist locally, reusing existing caches or
    downloading into %LOCALAPPDATA%\\Luna\\models\\xtts under a lock.
    """
    existing = resolve_existing_xtts_dir()
    if existing is not None:
        return existing

    xtts_root = get_xtts_dir()
    ok_space, free_bytes = check_disk_space(xtts_root, 2 * 1024 * 1024 * 1024)
    if not ok_space:
        raise RuntimeError(
            f"Insufficient disk space in {xtts_root}: need 2.0 GB, have {free_bytes / (1024**3):.1f} GB."
        )

    lock_file = xtts_root / ".xtts_download.lock"
    with open(lock_file, "w", encoding="utf-8") as _:
        # Re-check after acquiring lock
        existing = resolve_existing_xtts_dir()
        if existing is not None:
            return existing
        if on_progress:
            on_progress(0, 0, "Downloading XTTS v2 model weights...")
        os.environ.setdefault("COQUI_TOS_AGREED", "1")
        os.environ["TTS_HOME"] = str(xtts_root)
        from TTS.api import TTS
        TTS("tts_models/multilingual/multi-dataset/xtts_v2", progress_bar=False)
        resolved = resolve_existing_xtts_dir()
        if resolved is None:
            raise RuntimeError("XTTS v2 download finished but model.pth/config.json were not found.")
        return resolved


def ensure_kokoro_models(
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> tuple[Path, Path]:
    """Ensure Kokoro ONNX model and voices bin exist locally, downloading to managed dir if needed."""
    kdir = get_kokoro_dir()
    model_path = kdir / "kokoro-v1.0.onnx"
    voices_path = kdir / "voices-v1.0.bin"

    if not model_path.is_file():
        download_file_atomic(
            KOKORO_MODEL_URL,
            model_path,
            min_bytes=10 * 1024 * 1024,
            on_progress=on_progress,
        )
    if not voices_path.is_file():
        download_file_atomic(
            KOKORO_VOICES_URL,
            voices_path,
            min_bytes=1 * 1024 * 1024,
            on_progress=on_progress,
        )
    return model_path, voices_path


def get_magnitude_model_status(model_id: str = HUIHUI_9B_MODEL_ID) -> dict[str, Any]:
    """Check Magnitude runtime availability and whether `model_id` is installed."""
    from services.magnitude_lifecycle import find_magnitude_exe, is_magnitude_running

    exe = find_magnitude_exe()
    running = is_magnitude_running(timeout=0.5)
    installed = False
    listed_models: list[str] = []

    if running:
        try:
            resp = httpx.get("http://127.0.0.1:10100/inference/v1/models", timeout=1.0)
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                listed_models = [str(m.get("id", "")) for m in data if m.get("id")]
                installed = any(model_id in m or m in model_id for m in listed_models)
        except Exception:
            pass

    if not installed and exe:
        try:
            kwargs: dict[str, Any] = {
                "capture_output": True,
                "text": True,
                "timeout": 8.0,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run([exe, "models", "list"], **kwargs)
            out = (res.stdout or "") + "\n" + (res.stderr or "")
            short_name = model_id.split("/")[-1]
            if res.returncode == 0 and (model_id in out or short_name in out or "Huihui-Qwen3.5-9B" in out):
                installed = True
        except Exception:
            pass

    return {
        "runtime_found": bool(exe),
        "runtime_exe": exe or "",
        "server_running": running,
        "model_id": model_id,
        "model_installed": installed,
        "models_dir": str(get_magnitude_models_dir()),
    }


def pull_magnitude_model(
    model_id: str = HUIHUI_9B_MODEL_ID,
    min_free_bytes: int = 7 * 1024 * 1024 * 1024,
) -> tuple[bool, str]:
    """Pull a GGUF model via Magnitude CLI after checking runtime and disk space."""
    from services.magnitude_lifecycle import find_magnitude_exe

    exe = find_magnitude_exe()
    if not exe:
        return (
            False,
            "Magnitude CLI runtime was not found. Install Magnitude CLI or bundle it in runtime/magnitude/.",
        )

    models_dir = get_magnitude_models_dir()
    ok_space, free_bytes = check_disk_space(models_dir, min_free_bytes)
    if not ok_space:
        return (
            False,
            f"Insufficient disk space in {models_dir}: need {min_free_bytes / (1024**3):.1f} GB, "
            f"have {free_bytes / (1024**3):.1f} GB.",
        )

    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": 3600.0,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run([exe, "models", "pull", model_id], **kwargs)
        if res.returncode == 0:
            return True, f"Model '{model_id}' installed successfully."
        err = (res.stderr or res.stdout or "").strip()
        return False, f"Failed to pull '{model_id}': {err[-400:]}"
    except Exception as exc:
        return False, f"Failed to pull '{model_id}': {exc}"
