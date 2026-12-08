"""Shared HTTP client and process manager for local ComfyUI generation."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import httpx
from websockets.sync.client import connect as ws_connect

DEFAULT_COMFY_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
DEFAULT_COMFY_DIR = os.getenv("COMFYUI_DIR", r"F:\Luna Models\ComfyUI")
MODEL_EXTS = {".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf"}


@dataclass
class ComfyOutputFile:
    filename: str
    subfolder: str
    file_type: str


class ComfyClient:
    """Lightweight synchronous HTTP client for a local ComfyUI server."""

    def __init__(self, base_url: str = DEFAULT_COMFY_URL, comfy_dir: str = DEFAULT_COMFY_DIR):
        self.base_url = base_url.rstrip("/")
        self.comfy_dir = comfy_dir
        self.client_id = str(uuid.uuid4())

    def is_running(self, timeout: float = 1.5) -> bool:
        try:
            resp = httpx.get(f"{self.base_url}/system_stats", timeout=timeout)
            return resp.status_code == 200
        except Exception:
            return False

    def start_server(self, on_status=None, wait_seconds: int = 120) -> tuple[bool, str]:
        """Start ComfyUI headless in the background with --lowvram if not already running."""
        if self.is_running():
            return True, "ComfyUI is already running."

        comfy_path = Path(self.comfy_dir)
        main_py = comfy_path / "main.py"
        if not main_py.exists():
            return False, f"ComfyUI not found at {self.comfy_dir}"

        venv_python = comfy_path / "venv" / "Scripts" / "python.exe"
        python_exe = str(venv_python) if venv_python.exists() else "python"
        log_path = comfy_path / "comfyui_luna.log"

        if on_status:
            on_status("Starting local ComfyUI server (--lowvram)...")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

        try:
            log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
            proc = subprocess.Popen(
                [
                    python_exe,
                    str(main_py),
                    "--listen",
                    "127.0.0.1",
                    "--port",
                    "8188",
                    "--lowvram",
                    "--preview-method",
                    "auto",
                ],
                cwd=str(comfy_path),
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            log_fh.close()
        except Exception as exc:
            return False, f"Failed to launch ComfyUI: {exc}"

        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if self.is_running(timeout=1.5):
                return True, "ComfyUI started."
            if proc.poll() is not None:
                tail = ""
                try:
                    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    tail = "\n".join(lines[-8:])
                except Exception:
                    pass
                return False, f"ComfyUI exited early (code {proc.returncode}).\n{tail}".strip()
            time.sleep(1.0)

        return False, f"ComfyUI did not respond within {wait_seconds}s. Check {log_path}."

    def list_models(self, folder: str) -> list[str]:
        """List available models in a ComfyUI models subfolder (via API or disk fallback)."""
        if self.is_running(timeout=1.0):
            try:
                resp = httpx.get(f"{self.base_url}/models/{folder}", timeout=3.0)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list):
                        return sorted(str(x) for x in data)
            except Exception:
                pass

        folder_path = Path(self.comfy_dir) / "models" / folder
        if not folder_path.exists():
            return []

        found = []
        for path in folder_path.rglob("*"):
            if path.is_file() and path.suffix.lower() in MODEL_EXTS:
                found.append(str(path.relative_to(folder_path)).replace("\\", "/"))
        return sorted(found)

    def unload_ollama_vram(self):
        """Ask Ollama to unload active models so ComfyUI has full 8 GB VRAM."""
        try:
            ps_resp = httpx.get("http://localhost:11434/api/ps", timeout=1.5)
            if ps_resp.status_code != 200:
                return
            for model in ps_resp.json().get("models", []):
                name = model.get("name")
                if name:
                    httpx.post(
                        "http://localhost:11434/api/generate",
                        json={"model": name, "keep_alive": 0},
                        timeout=3.0,
                    )
        except Exception:
            pass

    def free_memory(self, unload_models: bool = True):
        """Ask ComfyUI to unload models and free CUDA cache."""
        try:
            httpx.post(
                f"{self.base_url}/free",
                json={"unload_models": unload_models, "free_memory": True},
                timeout=5.0,
            )
        except Exception:
            pass

    def interrupt(self):
        try:
            httpx.post(f"{self.base_url}/interrupt", timeout=3.0)
        except Exception:
            pass

    def upload_image(self, image_path: str) -> str:
        """Upload a local image to ComfyUI's input folder and return the server filename."""
        path = Path(image_path)
        with path.open("rb") as fh:
            files = {"image": (path.name, fh, "application/octet-stream")}
            resp = httpx.post(
                f"{self.base_url}/upload/image",
                files=files,
                data={"overwrite": "true"},
                timeout=30.0,
            )
        resp.raise_for_status()
        return resp.json()["name"]

    def queue_prompt(self, workflow: dict) -> str:
        resp = httpx.post(
            f"{self.base_url}/prompt",
            json={"prompt": workflow, "client_id": self.client_id},
            timeout=15.0,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"ComfyUI rejected workflow ({resp.status_code}): {resp.text}")
        data = resp.json()
        if data.get("node_errors"):
            raise RuntimeError(f"ComfyUI node errors: {data['node_errors']}")
        return data["prompt_id"]

    def run_workflow(
        self,
        workflow: dict,
        on_status=None,
        on_progress=None,
        cancel_check=None,
        timeout: float = 1800.0,
    ) -> dict:
        """Queue a workflow and stream step-by-step progress over ComfyUI's WebSocket."""
        ws_url = self.base_url.replace("http://", "ws://").replace("https://", "wss://")
        ws_url = f"{ws_url}/ws?clientId={self.client_id}"

        try:
            with ws_connect(ws_url, open_timeout=5, close_timeout=1) as ws:
                prompt_id = self.queue_prompt(workflow)
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if cancel_check and cancel_check():
                        self.interrupt()
                        raise RuntimeError("Generation cancelled.")

                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        # Check history in case execution finished without a final ws message
                        hist_resp = httpx.get(f"{self.base_url}/history/{prompt_id}", timeout=5.0)
                        if hist_resp.status_code == 200 and prompt_id in hist_resp.json():
                            entry = hist_resp.json()[prompt_id]
                            if entry.get("outputs"):
                                return entry
                        continue

                    if isinstance(raw, bytes):
                        continue

                    msg = json.loads(raw)
                    msg_type = msg.get("type")
                    data = msg.get("data", {})
                    if data.get("prompt_id") and data.get("prompt_id") != prompt_id:
                        continue

                    if msg_type == "progress":
                        val = int(data.get("value", 0))
                        mx = int(data.get("max", 0))
                        if mx > 0:
                            if on_progress:
                                on_progress(val, mx)
                            if on_status:
                                on_status(f"Generating: {val}/{mx} steps")
                    elif msg_type == "executing":
                        if data.get("node") is None and data.get("prompt_id") == prompt_id:
                            break
                    elif msg_type == "execution_error":
                        raise RuntimeError(
                            data.get("exception_message") or f"ComfyUI execution error: {data}"
                        )

                hist_resp = httpx.get(f"{self.base_url}/history/{prompt_id}", timeout=10.0)
                if hist_resp.status_code == 200 and prompt_id in hist_resp.json():
                    return hist_resp.json()[prompt_id]
                return self.wait_for_prompt(
                    prompt_id, on_status=on_status, cancel_check=cancel_check, timeout=60.0
                )
        except RuntimeError:
            raise
        except Exception:
            # Fallback to HTTP polling if WebSocket connection fails
            prompt_id = self.queue_prompt(workflow)
            return self.wait_for_prompt(
                prompt_id, on_status=on_status, cancel_check=cancel_check, timeout=timeout
            )

    def wait_for_prompt(
        self,
        prompt_id: str,
        on_status=None,
        cancel_check=None,
        poll_interval: float = 1.0,
        timeout: float = 1800.0,
    ) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if cancel_check and cancel_check():
                self.interrupt()
                raise RuntimeError("Generation cancelled.")

            hist_resp = httpx.get(f"{self.base_url}/history/{prompt_id}", timeout=10.0)
            if hist_resp.status_code == 200:
                hist_data = hist_resp.json()
                if prompt_id in hist_data:
                    entry = hist_data[prompt_id]
                    status = entry.get("status", {})
                    if status.get("status_str") == "error":
                        msgs = status.get("messages", [])
                        raise RuntimeError(f"ComfyUI execution error: {msgs}")
                    if entry.get("outputs"):
                        return entry

            if on_status:
                try:
                    q_resp = httpx.get(f"{self.base_url}/queue", timeout=5.0)
                    if q_resp.status_code == 200:
                        q_data = q_resp.json()
                        running_ids = [item[1] for item in q_data.get("queue_running", []) if len(item) > 1]
                        pending_ids = [item[1] for item in q_data.get("queue_pending", []) if len(item) > 1]
                        if prompt_id in running_ids:
                            on_status("Generating on GPU...")
                        elif prompt_id in pending_ids:
                            pos = pending_ids.index(prompt_id) + 1
                            on_status(f"Queued (position {pos})...")
                except Exception:
                    pass

            time.sleep(poll_interval)

        self.interrupt()
        raise TimeoutError("ComfyUI generation timed out.")

    def download_output(self, file_info: dict, dest_path: str) -> str:
        params = {
            "filename": file_info["filename"],
            "subfolder": file_info.get("subfolder", ""),
            "type": file_info.get("type", "output"),
        }
        resp = httpx.get(f"{self.base_url}/view", params=params, timeout=60.0)
        resp.raise_for_status()
        out = Path(dest_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(resp.content)
        return str(out)
