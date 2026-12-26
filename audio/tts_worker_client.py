"""Lifecycle and local TCP IPC client for isolated TTS worker processes."""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Optional

import numpy as np
import soundfile as sf

from utils.logger import get_log_dir, get_logger
from utils.paths import PROJECT_ROOT, get_config_path, is_frozen, resource_path

_log = get_logger("tts.worker_client")

_clients_lock = threading.Lock()
_clients: dict[str, "TTSWorkerClient"] = {}


def _send_msg(conn: socket.socket, obj: dict[str, Any]) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    conn.sendall(struct.pack(">I", len(data)) + data)


def _recv_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Worker socket closed")
        buf.extend(chunk)
    return bytes(buf)


def _recv_msg(conn: socket.socket) -> dict[str, Any]:
    raw_len = _recv_exact(conn, 4)
    (length,) = struct.unpack(">I", raw_len)
    if length <= 0 or length > 16 * 1024 * 1024:
        raise ValueError(f"Invalid worker response length: {length}")
    payload = _recv_exact(conn, length)
    return json.loads(payload.decode("utf-8"))


def resolve_worker_command(engine: str) -> tuple[list[str], str]:
    """
    Resolve (command_prefix, working_dir) for the isolated TTS worker process.
    """
    # 1. Explicit environment override
    env_specific = os.environ.get(f"LUNA_{engine.upper()}_WORKER", "").strip()
    env_python = os.environ.get("LUNA_TTS_WORKER_PYTHON", "").strip()
    for candidate in (env_specific, env_python):
        if candidate and os.path.isfile(candidate):
            if candidate.lower().endswith(".exe") and "python" not in os.path.basename(candidate).lower():
                return [candidate], str(Path(candidate).parent)
            worker_script = str(resource_path("audio/tts_worker.py"))
            return [candidate, worker_script], str(resource_path("."))

    # 2. Bundled standalone worker executable or isolated Python runtime under workers/
    worker_script = resource_path("audio/tts_worker.py")
    worker_roots = [resource_path("workers")]
    if is_frozen():
        worker_roots.insert(0, Path(sys.executable).resolve().parent / "workers")

    for workers_dir in worker_roots:
        for exe_candidate in (
            workers_dir / engine / "tts_worker.exe",
            workers_dir / "tts_worker" / "tts_worker.exe",
            workers_dir / "tts_worker.exe",
        ):
            if exe_candidate.is_file():
                return [str(exe_candidate)], str(exe_candidate.parent)

        for py_candidate in (
            workers_dir / engine / "python.exe",
            workers_dir / engine / "Scripts" / "python.exe",
            workers_dir / "python" / "python.exe",
            workers_dir / "venv" / "Scripts" / "python.exe",
        ):
            if py_candidate.is_file():
                return [str(py_candidate), str(worker_script)], str(resource_path("."))

    # 3. Dev mode (non-frozen): use current Python interpreter
    if not is_frozen():
        return [sys.executable, str(PROJECT_ROOT / "audio" / "tts_worker.py")], str(PROJECT_ROOT)

    # 4. Frozen fallback via config/worker_runtime.json (if built against local venv)
    cfg_path = get_config_path("config/worker_runtime.json")
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            py_exe = cfg.get("python_exe", "")
            proj_root = cfg.get("project_root", "") or str(resource_path("."))
            if py_exe and os.path.isfile(py_exe):
                script = Path(proj_root) / "audio" / "tts_worker.py"
                if not script.is_file():
                    script = worker_script
                return [py_exe, str(script)], str(proj_root)
        except Exception as exc:
            _log.warning("Failed to read worker_runtime.json: %s", exc)

    raise FileNotFoundError(
        f"No isolated Python runtime or worker executable found for TTS engine '{engine}'."
    )


class TTSWorkerClient:
    """Manages a single isolated TTS worker subprocess with health checks & auto-restart."""

    def __init__(self, engine: str):
        self.engine = engine
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._port: int = 0
        self._token: str = ""
        self._log_file = None
        self._last_start_ms: float = 0.0

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and self._port > 0

    def _start(self) -> None:
        self._kill_proc()
        cmd_prefix, cwd = resolve_worker_command(self.engine)
        self._token = secrets.token_hex(16)
        cmd = [
            *cmd_prefix,
            "--engine",
            self.engine,
            "--token",
            self._token,
            "--parent-pid",
            str(os.getpid()),
        ]

        log_path = get_log_dir() / f"tts_worker_{self.engine}.log"
        self._log_file = open(log_path, "a", encoding="utf-8", buffering=1)

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = cwd + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

        kwargs: dict[str, Any] = {
            "cwd": cwd,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": self._log_file,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )

        t0 = time.perf_counter()
        self._proc = subprocess.Popen(cmd, **kwargs)
        port = self._wait_for_ready(timeout=20.0)
        self._port = port
        self._last_start_ms = (time.perf_counter() - t0) * 1000.0
        _log.info(
            "Started TTS worker (engine=%s, pid=%s, port=%s, startup_ms=%.1f)",
            self.engine,
            self._proc.pid,
            self._port,
            self._last_start_ms,
        )

    def _wait_for_ready(self, timeout: float = 20.0) -> int:
        assert self._proc is not None and self._proc.stdout is not None
        deadline = time.monotonic() + timeout
        result: dict[str, Any] = {"port": 0, "error": None}

        def _reader():
            try:
                while time.monotonic() < deadline:
                    line = self._proc.stdout.readline()
                    if not line:
                        break
                    line = line.strip()
                    if line.startswith("READY "):
                        for part in line.split():
                            if part.startswith("port="):
                                result["port"] = int(part.split("=", 1)[1])
                                return
            except Exception as exc:
                result["error"] = exc

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=timeout)

        if result["port"] <= 0:
            code = self._proc.poll()
            self._kill_proc()
            raise RuntimeError(
                f"TTS worker '{self.engine}' failed to start (exit={code}, err={result['error']})."
            )
        return result["port"]

    def _ensure_started(self) -> None:
        if not self.is_alive():
            self._start()

    def _rpc(self, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        req = {**payload, "token": self._token}
        with socket.create_connection(("127.0.0.1", self._port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            _send_msg(sock, req)
            return _recv_msg(sock)

    def _call_with_restart(self, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        with self._lock:
            last_exc: Optional[Exception] = None
            for attempt in range(2):
                try:
                    self._ensure_started()
                    resp = self._rpc(payload, timeout=timeout)
                    if not resp.get("ok"):
                        raise RuntimeError(resp.get("error") or "Worker returned failure")
                    return resp
                except (OSError, ConnectionError, TimeoutError, socket.timeout, RuntimeError) as exc:
                    last_exc = exc
                    # Only auto-restart on transport/process failures or dead worker
                    if isinstance(exc, RuntimeError) and self.is_alive():
                        raise
                    _log.warning(
                        "TTS worker '%s' RPC failed (attempt %d/2): %s — restarting worker",
                        self.engine,
                        attempt + 1,
                        exc,
                    )
                    self._kill_proc()
            raise RuntimeError(f"TTS worker '{self.engine}' failed after restart: {last_exc}")

    def ping(self, timeout: float = 5.0) -> dict[str, Any]:
        return self._call_with_restart({"cmd": "ping"}, timeout=timeout)

    def warm(self, timeout: float = 300.0, model_size: str = "base") -> dict[str, Any]:
        return self._call_with_restart({"cmd": "warm", "model_size": model_size}, timeout=timeout)

    def transcribe(
        self,
        audio: np.ndarray,
        model_size: str = "base",
        language: Optional[str] = None,
        timeout: float = 45.0,
    ) -> str:
        audio_path = os.path.join(tempfile.gettempdir(), f"luna_wstt_{uuid.uuid4().hex}.npy")
        try:
            np.save(audio_path, np.asarray(audio, dtype=np.float32), allow_pickle=False)
            resp = self._call_with_restart(
                {
                    "cmd": "transcribe",
                    "audio_path": audio_path,
                    "model_size": model_size,
                    "language": language,
                },
                timeout=timeout,
            )
            return str(resp.get("text") or "").strip()
        finally:
            if os.path.exists(audio_path):
                try:
                    os.remove(audio_path)
                except OSError:
                    pass

    def synthesize(
        self,
        text: str,
        voice_id: str = "",
        language: str = "en",
        speed: float = 1.0,
        emotion: str = "neutral",
        intensity: float = 0.8,
        sample_path: str = "",
        timeout: Optional[float] = None,
    ) -> tuple[np.ndarray, int]:
        if timeout is None:
            timeout = 120.0 if self.engine == "xtts_v2" else 30.0
        out_wav = os.path.join(tempfile.gettempdir(), f"luna_wtts_{uuid.uuid4().hex}.wav")
        try:
            resp = self._call_with_restart(
                {
                    "cmd": "synthesize",
                    "text": text,
                    "voice_id": voice_id,
                    "language": language,
                    "speed": float(speed),
                    "emotion": emotion,
                    "intensity": float(intensity),
                    "sample_path": sample_path,
                    "out_wav": out_wav,
                },
                timeout=timeout,
            )
            audio, sr = sf.read(out_wav, dtype="float32")
            return np.asarray(audio, dtype=np.float32), int(resp.get("sample_rate") or sr)
        finally:
            if os.path.exists(out_wav):
                try:
                    os.remove(out_wav)
                except OSError:
                    pass

    def _kill_proc(self) -> None:
        proc = self._proc
        self._proc = None
        self._port = 0
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None

    def shutdown(self) -> None:
        with self._lock:
            if self.is_alive():
                try:
                    self._rpc({"cmd": "shutdown"}, timeout=2.0)
                except Exception:
                    pass
            self._kill_proc()


def get_tts_worker(engine: str) -> TTSWorkerClient:
    """Return the shared TTSWorkerClient for `kokoro_onnx` or `xtts_v2`."""
    with _clients_lock:
        client = _clients.get(engine)
        if client is None:
            client = TTSWorkerClient(engine)
            _clients[engine] = client
        return client


def shutdown_all_tts_workers() -> None:
    with _clients_lock:
        for client in list(_clients.values()):
            try:
                client.shutdown()
            except Exception:
                pass
        _clients.clear()


atexit.register(shutdown_all_tts_workers)
