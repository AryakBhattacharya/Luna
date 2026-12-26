"""Isolated TTS worker process for Kokoro ONNX and Coqui XTTS v2.

Runs in a separate Python process (free of PyQt6 DLLs) and communicates
with the main Luna process over a local authenticated TCP socket.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
import soundfile as sf


def _is_parent_alive(parent_pid: int) -> bool:
    if parent_pid <= 0:
        return True
    if sys.platform == "win32":
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, int(parent_pid))
        if not handle:
            return False
        try:
            WAIT_TIMEOUT = 0x00000102
            res = ctypes.windll.kernel32.WaitForSingleObject(handle, 0)
            return res == WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(parent_pid, 0)
        return True
    except OSError:
        return False


def _recv_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Socket closed")
        buf.extend(chunk)
    return bytes(buf)


def _recv_msg(conn: socket.socket) -> dict[str, Any]:
    raw_len = _recv_exact(conn, 4)
    (length,) = struct.unpack(">I", raw_len)
    if length <= 0 or length > 16 * 1024 * 1024:
        raise ValueError(f"Invalid message length: {length}")
    payload = _recv_exact(conn, length)
    return json.loads(payload.decode("utf-8"))


def _send_msg(conn: socket.socket, obj: dict[str, Any]) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    conn.sendall(struct.pack(">I", len(data)) + data)


class _KokoroBackend:
    def __init__(self):
        self._kokoro = None

    @staticmethod
    def _find_files() -> tuple[Optional[str], Optional[str]]:
        candidates = []
        env_dir = os.environ.get("LUNA_KOKORO_DIR", "").strip()
        if env_dir:
            candidates.append(env_dir)
        # Prefer existing developer collection F:\Luna Models\Kokoro before managed dir
        if os.path.exists(r"F:\Luna Models\Kokoro"):
            candidates.append(r"F:\Luna Models\Kokoro")
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            candidates.append(os.path.join(local_app, "Luna", "models", "kokoro"))
        candidates.append(str(Path.home() / "Luna Models" / "Kokoro"))
        candidates.append(str(Path(__file__).resolve().parent.parent / "audio" / "models"))
        for base in candidates:
            m = os.path.join(base, "kokoro-v1.0.onnx")
            v = os.path.join(base, "voices-v1.0.bin")
            if os.path.exists(m) and os.path.exists(v):
                return m, v
        return None, None

    @property
    def loaded(self) -> bool:
        return self._kokoro is not None

    @property
    def device(self) -> str:
        return "cpu"

    def warm(self) -> None:
        if self._kokoro is not None:
            return
        m, v = self._find_files()
        if not m or not v:
            from services.model_manager import ensure_kokoro_models
            mp, vp = ensure_kokoro_models()
            m, v = str(mp), str(vp)
        from kokoro_onnx import Kokoro
        self._kokoro = Kokoro(m, v)

    def _blended_style(self, base_voice: str, emotion: str, intensity: float):
        base = self._kokoro.get_voice_style(base_voice)
        emo_target_map = {
            "excited": "af_sky",
            "happy": "af_bella",
            "playful": "af_sky",
            "surprised": "af_sky",
            "concerned": "af_nicole",
            "sad": "af_nicole",
            "reassuring": "af_aoede",
            "affectionate": "af_nicole",
            "whispering": "af_nicole",
            "serious": "af_sarah",
            "skeptical": "af_alloy",
            "frustrated": "af_sarah",
            "curious": "af_heart",
            "thoughtful": "af_aoede",
        }
        target_name = emo_target_map.get(emotion)
        if not target_name or target_name == base_voice:
            return base
        try:
            target = self._kokoro.get_voice_style(target_name)
            w = max(0.0, min(0.35, 0.28 * float(intensity)))
            return (1.0 - w) * base + w * target
        except Exception:
            return base

    def synthesize(self, req: dict[str, Any]) -> tuple[str, int]:
        self.warm()
        text = str(req.get("text", "") or "").strip()
        if not text:
            raise ValueError("Empty text")
        voice_id = str(req.get("voice_id") or "af_heart")
        lang = str(req.get("language") or "en-us")
        speed = float(req.get("speed", 1.0))
        emotion = str(req.get("emotion") or "neutral")
        intensity = float(req.get("intensity", 0.8))
        out_wav = str(req["out_wav"])

        style_vec = self._blended_style(voice_id, emotion, intensity)
        samples, sr = self._kokoro.create(text, voice=style_vec, speed=speed, lang=lang)
        arr = np.asarray(samples, dtype=np.float32)
        nz = np.where(np.abs(arr) > 0.003)[0]
        if len(nz) > 0:
            pad = int(sr * 0.04)
            arr = arr[max(0, nz[0] - pad):min(len(arr), nz[-1] + pad)]
        os.makedirs(os.path.dirname(out_wav), exist_ok=True)
        sf.write(out_wav, arr, int(sr), subtype="FLOAT")
        return out_wav, int(sr)


class _XTTSBackend:
    def __init__(self):
        self._xtts = None
        self._device = "cpu"
        self._latents_cache: dict[tuple[str, float], tuple[Any, Any]] = {}

    @property
    def loaded(self) -> bool:
        return self._xtts is not None

    @property
    def device(self) -> str:
        return self._device

    @staticmethod
    def _resolve_local_xtts_dir() -> Optional[str]:
        try:
            from services.model_manager import resolve_existing_xtts_dir
            found = resolve_existing_xtts_dir()
            if found is not None:
                return str(found)
        except Exception:
            pass
        candidates = []
        tts_home = os.environ.get("TTS_HOME", "").strip()
        if tts_home:
            candidates.append(os.path.join(tts_home, "tts_models--multilingual--multi-dataset--xtts_v2"))
            candidates.append(os.path.join(tts_home, "tts", "tts_models--multilingual--multi-dataset--xtts_v2"))
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            candidates.append(os.path.join(local_app, "Luna", "models", "xtts", "tts_models--multilingual--multi-dataset--xtts_v2"))
            candidates.append(os.path.join(local_app, "Luna", "models", "xtts", "tts", "tts_models--multilingual--multi-dataset--xtts_v2"))
            candidates.append(os.path.join(local_app, "tts", "tts_models--multilingual--multi-dataset--xtts_v2"))
        candidates.append(os.path.expanduser("~/.local/share/tts/tts_models--multilingual--multi-dataset--xtts_v2"))
        hf_snapshots = Path.home() / ".cache" / "huggingface" / "hub" / "models--tts-hub--XTTS-v2" / "snapshots"
        if hf_snapshots.is_dir():
            for snap in sorted(hf_snapshots.iterdir(), reverse=True):
                if snap.is_dir():
                    candidates.append(str(snap))
        for d in candidates:
            if (
                os.path.isdir(d)
                and os.path.isfile(os.path.join(d, "model.pth"))
                and os.path.isfile(os.path.join(d, "config.json"))
            ):
                return d
        return None

    def warm(self) -> None:
        if self._xtts is not None:
            return
        os.environ.setdefault("COQUI_TOS_AGREED", "1")
        if not os.environ.get("TTS_HOME", "").strip():
            local_app = os.environ.get("LOCALAPPDATA", "").strip()
            if local_app:
                os.environ["TTS_HOME"] = os.path.join(local_app, "Luna", "models", "xtts")
        local_dir = self._resolve_local_xtts_dir()
        if local_dir is None:
            from services.model_manager import ensure_xtts_model
            local_dir = str(ensure_xtts_model())
        import torch
        import torchaudio

        def _sf_load(path, *args, **kwargs):
            data, sr = sf.read(path, dtype="float32")
            tensor = torch.from_numpy(data).float()
            tensor = tensor.unsqueeze(0) if tensor.ndim == 1 else tensor.T
            return tensor, sr

        torchaudio.load = _sf_load
        from TTS.api import TTS

        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        local_dir = self._resolve_local_xtts_dir()
        if local_dir:
            prev_offline = os.environ.get("HF_HUB_OFFLINE")
            os.environ["HF_HUB_OFFLINE"] = "1"
            try:
                self._xtts = TTS(
                    model_path=local_dir,
                    config_path=os.path.join(local_dir, "config.json"),
                    progress_bar=False,
                ).to(self._device)
            finally:
                if prev_offline is None:
                    os.environ.pop("HF_HUB_OFFLINE", None)
                else:
                    os.environ["HF_HUB_OFFLINE"] = prev_offline
        else:
            self._xtts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(self._device)

    def synthesize(self, req: dict[str, Any]) -> tuple[str, int]:
        self.warm()
        text = str(req.get("text", "") or "").strip()
        if not text:
            raise ValueError("Empty text")
        sample = str(req.get("sample_path") or "").strip()
        if not sample or not os.path.exists(sample):
            raise FileNotFoundError(f"XTTS speaker sample not found: {sample}")
        lang = (str(req.get("language") or "en"))[:2] or "en"
        speed = float(req.get("speed", 1.0))
        out_wav = str(req["out_wav"])
        os.makedirs(os.path.dirname(out_wav), exist_ok=True)

        synthesizer = getattr(self._xtts, "synthesizer", None)
        xtts_model = getattr(synthesizer, "tts_model", None) if synthesizer is not None else None
        if xtts_model is not None and hasattr(xtts_model, "get_conditioning_latents") and hasattr(xtts_model, "inference"):
            abs_sample = os.path.abspath(sample)
            mtime = os.path.getmtime(abs_sample)
            cache_key = (abs_sample, mtime)
            latents = self._latents_cache.get(cache_key)
            if latents is None:
                latents = xtts_model.get_conditioning_latents(audio_path=[abs_sample])
                self._latents_cache[cache_key] = latents
            gpt_cond_latent, speaker_embedding = latents
            out = xtts_model.inference(
                text=text,
                language=lang,
                gpt_cond_latent=gpt_cond_latent,
                speaker_embedding=speaker_embedding,
                speed=speed,
            )
            wav_arr = np.asarray(out["wav"], dtype=np.float32)
            sf.write(out_wav, wav_arr, 24000, subtype="FLOAT")
            return out_wav, 24000

        self._xtts.tts_to_file(
            text=text,
            speaker_wav=sample,
            language=lang,
            file_path=out_wav,
            speed=speed,
        )
        return out_wav, 24000


class _WhisperBackend:
    def __init__(self):
        self._model = None
        self._model_size = "base"
        self._device = "cpu"

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def device(self) -> str:
        return self._device

    def warm(self, model_size: str = "base") -> None:
        if self._model is not None and self._model_size == model_size:
            return
        import ctranslate2
        from faster_whisper import WhisperModel

        hw_device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        compute_type = "float16" if hw_device == "cuda" else "int8"
        self._device = hw_device
        self._model_size = model_size
        self._model = WhisperModel(model_size, device=hw_device, compute_type=compute_type)

    def transcribe(self, req: dict[str, Any]) -> str:
        model_size = str(req.get("model_size") or "base")
        self.warm(model_size=model_size)
        audio_path = str(req["audio_path"])
        audio = np.load(audio_path, allow_pickle=False)
        kwargs: dict[str, Any] = {
            "beam_size": int(req.get("beam_size", 1)),
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "initial_prompt": str(
                req.get("initial_prompt")
                or "Luna, weather, calendar, drive, gmail, tasks, timer, open, search."
            ),
        }
        lang = req.get("language")
        if lang:
            kwargs["language"] = str(lang)
        segments, _ = self._model.transcribe(audio, **kwargs)
        return " ".join(seg.text.strip() for seg in segments).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Luna isolated voice worker")
    parser.add_argument("--engine", required=True, choices=["kokoro_onnx", "xtts_v2", "faster_whisper"])
    parser.add_argument("--token", required=True)
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()

    if args.engine == "kokoro_onnx":
        backend = _KokoroBackend()
    elif args.engine == "xtts_v2":
        backend = _XTTSBackend()
    else:
        backend = _WhisperBackend()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    srv.settimeout(1.0)
    port = srv.getsockname()[1]

    # Emit handshake on original stdout, then redirect stdout -> stderr
    orig_stdout = sys.stdout
    orig_stdout.write(f"READY port={port} pid={os.getpid()}\n")
    orig_stdout.flush()
    sys.stdout = sys.stderr

    stop_event = threading.Event()
    if args.parent_pid > 0:
        def _watchdog():
            while not stop_event.is_set():
                if not _is_parent_alive(args.parent_pid):
                    stop_event.set()
                    break
                stop_event.wait(2.0)

        threading.Thread(target=_watchdog, daemon=True).start()

    try:
        while not stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                try:
                    req = _recv_msg(conn)
                    if req.get("token") != args.token:
                        _send_msg(conn, {"ok": False, "error": "Unauthorized"})
                        continue
                    cmd = req.get("cmd")
                    if cmd == "ping":
                        _send_msg(
                            conn,
                            {
                                "ok": True,
                                "engine": args.engine,
                                "pid": os.getpid(),
                                "loaded": backend.loaded,
                                "device": backend.device,
                            },
                        )
                    elif cmd == "warm":
                        t0 = time.perf_counter()
                        if isinstance(backend, _WhisperBackend):
                            backend.warm(model_size=str(req.get("model_size") or "base"))
                        else:
                            backend.warm()
                        _send_msg(
                            conn,
                            {
                                "ok": True,
                                "engine": args.engine,
                                "device": backend.device,
                                "load_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                            },
                        )
                    elif cmd == "transcribe":
                        if not isinstance(backend, _WhisperBackend):
                            _send_msg(conn, {"ok": False, "error": "transcribe only supported for faster_whisper"})
                            continue
                        t0 = time.perf_counter()
                        text = backend.transcribe(req)
                        _send_msg(
                            conn,
                            {
                                "ok": True,
                                "engine": args.engine,
                                "device": backend.device,
                                "text": text,
                                "transcribe_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                            },
                        )
                    elif cmd == "synthesize":
                        t0 = time.perf_counter()
                        out_wav, sr = backend.synthesize(req)
                        _send_msg(
                            conn,
                            {
                                "ok": True,
                                "engine": args.engine,
                                "device": backend.device,
                                "out_wav": out_wav,
                                "sample_rate": sr,
                                "synth_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                            },
                        )
                    elif cmd == "shutdown":
                        _send_msg(conn, {"ok": True})
                        stop_event.set()
                    else:
                        _send_msg(conn, {"ok": False, "error": f"Unknown command: {cmd}"})
                except Exception as exc:
                    try:
                        _send_msg(conn, {"ok": False, "error": str(exc)})
                    except Exception:
                        pass
    finally:
        srv.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
