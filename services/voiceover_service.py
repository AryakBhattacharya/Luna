"""Modular local Voiceover & TTS service (Kokoro ONNX, Coqui XTTS-v2, Edge/System fallbacks)."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid

import httpx
import soundfile as sf

KOKORO_DIR = (
    r"F:\Luna Models\Kokoro"
    if os.path.exists(r"F:\Luna Models")
    else str(Path.home() / "Luna Models" / "Kokoro")
)
KOKORO_MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
KOKORO_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"

NARRATION_PRESETS = {
    "Documentary": {"speed": 0.95, "pause_ms": 350},
    "Cinematic": {"speed": 0.90, "pause_ms": 450},
    "Dramatic": {"speed": 0.88, "pause_ms": 500},
    "Conversational": {"speed": 1.02, "pause_ms": 220},
    "Educational": {"speed": 0.98, "pause_ms": 300},
    "Storytelling": {"speed": 0.94, "pause_ms": 380},
    "News presenter": {"speed": 1.06, "pause_ms": 180},
}

KOKORO_VOICES = [
    ("af_heart", "Heart (US Female)", "en-us", "Female"),
    ("af_bella", "Bella (US Female)", "en-us", "Female"),
    ("af_nicole", "Nicole (US Female)", "en-us", "Female"),
    ("af_sarah", "Sarah (US Female)", "en-us", "Female"),
    ("am_adam", "Adam (US Male)", "en-us", "Male"),
    ("am_fenrir", "Fenrir (US Male)", "en-us", "Male"),
    ("am_michael", "Michael (US Male)", "en-us", "Male"),
    ("bf_emma", "Emma (UK Female)", "en-gb", "Female"),
    ("bm_george", "George (UK Male)", "en-gb", "Male"),
]


@dataclass
class VoiceoverResult:
    success: bool
    file_path: str = ""
    mp3_path: str = ""
    duration: float = 0.0
    engine: str = ""
    exceeds_scene: bool = False
    scene_duration: float = 0.0
    error: str = ""


def estimate_narration_duration(text: str, speed: float = 1.0) -> float:
    words = len(re.findall(r"\S+", text or ""))
    if words == 0:
        return 0.0
    sentences = max(1, len(re.findall(r"[.!?]+", text or "")))
    base_sec = (words / 2.4) / max(0.5, float(speed))
    return round(base_sec + (sentences - 1) * 0.25, 2)


def get_wav_duration(wav_path: str) -> float:
    try:
        info = sf.info(wav_path)
        return round(float(info.duration), 2)
    except Exception:
        return 0.0


def apply_pronunciation_overrides(text: str, overrides_text: str) -> str:
    """Apply 'word=pronunciation' lines to narration text."""
    out = text or ""
    for line in (overrides_text or "").splitlines():
        if "=" not in line:
            continue
        src, dst = line.split("=", 1)
        src, dst = src.strip(), dst.strip()
        if src:
            out = re.sub(rf"\b{re.escape(src)}\b", dst, out, flags=re.IGNORECASE)
    return out


class TTSEngineAdapter:
    name: str = "base"

    def synthesize(
        self,
        text: str,
        out_wav: str,
        voice_id: str = "",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        on_status=None,
    ) -> str:
        raise NotImplementedError

    def unload(self):
        pass


class KokoroAdapter(TTSEngineAdapter):
    name = "kokoro"

    def __init__(self):
        self._kokoro = None

    def _ensure_loaded(self, on_status=None):
        if self._kokoro is not None:
            return
        os.makedirs(KOKORO_DIR, exist_ok=True)
        model_path = Path(KOKORO_DIR) / "kokoro-v1.0.onnx"
        voices_path = Path(KOKORO_DIR) / "voices-v1.0.bin"

        for url, dest in ((KOKORO_MODEL_URL, model_path), (KOKORO_VOICES_URL, voices_path)):
            if not dest.exists():
                if on_status:
                    on_status(f"Downloading {dest.name} to {KOKORO_DIR}...")
                with httpx.stream("GET", url, follow_redirects=True, timeout=180.0) as resp:
                    resp.raise_for_status()
                    with open(dest, "wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                            fh.write(chunk)

        from kokoro_onnx import Kokoro
        if on_status:
            on_status("Loading Kokoro ONNX...")
        self._kokoro = Kokoro(str(model_path), str(voices_path))

    def synthesize(
        self,
        text: str,
        out_wav: str,
        voice_id: str = "af_heart",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        on_status=None,
    ) -> str:
        self._ensure_loaded(on_status=on_status)
        lang_map = {
            "en": "en-us",
            "en-us": "en-us",
            "en-gb": "en-gb",
            "fr": "fr-fr",
            "es": "es",
            "ja": "ja",
        }
        k_lang = lang_map.get((language or "en").lower(), "en-us")
        samples, sr = self._kokoro.create(
            text,
            voice=voice_id or "af_heart",
            speed=max(0.5, min(2.0, float(speed))),
            lang=k_lang,
        )
        Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_wav, samples, sr)
        return out_wav

    def unload(self):
        self._kokoro = None


class XTTSAdapter(TTSEngineAdapter):
    name = "xtts_v2"

    def __init__(self):
        self._tts = None

    def _ensure_loaded(self, use_gpu: bool = False, on_status=None):
        if self._tts is not None:
            return
        os.environ.setdefault("COQUI_TOS_AGREED", "1")
        import torch
        import torchaudio

        def _sf_load(path, *args, **kwargs):
            data, sr = sf.read(path, dtype="float32")
            tensor = torch.from_numpy(data).float()
            tensor = tensor.unsqueeze(0) if tensor.ndim == 1 else tensor.T
            return tensor, sr

        torchaudio.load = _sf_load
        from TTS.api import TTS

        device = "cuda" if (use_gpu and torch.cuda.is_available()) else "cpu"
        if on_status:
            on_status(f"Loading Coqui XTTS-v2 ({device})...")
        self._tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)

    def synthesize(
        self,
        text: str,
        out_wav: str,
        voice_id: str = "",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        on_status=None,
    ) -> str:
        if not sample_path or not os.path.exists(sample_path):
            fallback = os.path.join("audio", "voices", "Starling.wav")
            sample_path = fallback if os.path.exists(fallback) else ""
        if not sample_path:
            raise RuntimeError("XTTS-v2 requires a reference voice .wav sample.")

        self._ensure_loaded(use_gpu=False, on_status=on_status)
        Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
        self._tts.tts_to_file(
            text=text,
            speaker_wav=sample_path,
            language=(language or "en")[:2].lower(),
            speed=max(0.5, min(2.0, float(speed))),
            file_path=out_wav,
        )
        return out_wav

    def unload(self):
        self._tts = None


class EdgeTTSAdapter(TTSEngineAdapter):
    name = "edge_tts"

    def synthesize(
        self,
        text: str,
        out_wav: str,
        voice_id: str = "en-US-JennyNeural",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        on_status=None,
    ) -> str:
        import asyncio
        import edge_tts

        rate_pct = int(round((float(speed) - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        tmp_mp3 = os.path.join(tempfile.gettempdir(), f"luna_edge_{uuid.uuid4().hex}.mp3")

        async def _save():
            comm = edge_tts.Communicate(text, voice_id or "en-US-JennyNeural", rate=rate_str)
            await comm.save(tmp_mp3)

        asyncio.run(_save())
        Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-i", tmp_mp3, "-ar", "24000", "-ac", "1", out_wav],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if os.path.exists(tmp_mp3):
            os.remove(tmp_mp3)
        return out_wav


class VoiceoverService:
    """Facade managing TTS adapters, synthesis, and optional MP3 export."""

    def __init__(self):
        self.adapters: dict[str, TTSEngineAdapter] = {
            "kokoro": KokoroAdapter(),
            "xtts_v2": XTTSAdapter(),
            "edge_tts": EdgeTTSAdapter(),
        }

    def unload_all(self):
        for adapter in self.adapters.values():
            adapter.unload()

    def synthesize(
        self,
        text: str,
        out_wav: str,
        engine: str = "kokoro",
        voice_id: str = "",
        sample_path: str = "",
        language: str = "en",
        speed: float = 1.0,
        pronunciation_overrides: str = "",
        export_mp3: bool = False,
        on_status=None,
    ) -> VoiceoverResult:
        cleaned = apply_pronunciation_overrides((text or "").strip(), pronunciation_overrides)
        if not cleaned:
            return VoiceoverResult(success=False, error="Narration text is empty.")

        adapter = self.adapters.get(engine)
        if not adapter:
            return VoiceoverResult(success=False, error=f"Unsupported TTS engine: {engine}")

        try:
            if on_status:
                on_status(f"Synthesizing narration ({engine})...")
            adapter.synthesize(
                cleaned,
                out_wav=out_wav,
                voice_id=voice_id,
                sample_path=sample_path,
                language=language,
                speed=speed,
                on_status=on_status,
            )
            dur = get_wav_duration(out_wav)
            mp3_path = ""
            if export_mp3 and os.path.exists(out_wav):
                mp3_path = str(Path(out_wav).with_suffix(".mp3"))
                subprocess.run(
                    ["ffmpeg", "-nostdin", "-y", "-i", out_wav, "-b:a", "192k", mp3_path],
                    check=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            return VoiceoverResult(
                success=True,
                file_path=out_wav,
                mp3_path=mp3_path,
                duration=dur,
                engine=engine,
            )
        except Exception as exc:
            return VoiceoverResult(success=False, engine=engine, error=str(exc))
