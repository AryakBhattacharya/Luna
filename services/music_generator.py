"""Local Background Music generation service (MusicGen via Transformers) + SFX suggestions."""

from dataclasses import dataclass
import os
from pathlib import Path

import numpy as np
import soundfile as sf

MUSICGEN_MODEL_ID = "facebook/musicgen-small"
MUSICGEN_CACHE_DIR = (
    r"F:\Luna Models\MusicGen"
    if os.path.exists(r"F:\Luna Models")
    else str(Path.home() / "Luna Models" / "MusicGen")
)

MUSIC_GENRES = [
    "Orchestral",
    "Cinematic",
    "Medieval",
    "Fantasy",
    "Ambient",
    "Electronic",
    "Documentary",
]

MUSIC_MOODS = [
    "Mysterious",
    "Cinematic",
    "Suspenseful",
    "Emotional",
    "Epic",
    "Whimsical",
    "Nostalgic",
    "Dark",
    "Peaceful",
]

SFX_KEYWORD_SUGGESTIONS = {
    "river": "River flowing",
    "water": "Water splashing",
    "splash": "Water splashing",
    "bridge": "Wooden bridge creaking",
    "wood": "Timber breaking",
    "collapse": "Timber breaking",
    "fall": "Timber breaking",
    "wind": "Wind howling",
    "storm": "Thunder & rain",
    "rain": "Rain falling",
    "thunder": "Thunder rumble",
    "fire": "Fire crackling",
    "torch": "Fire crackling",
    "march": "Medieval footsteps",
    "footstep": "Medieval footsteps",
    "walk": "Medieval footsteps",
    "crowd": "Distant crowds",
    "village": "Distant crowds",
    "sword": "Metal & hammer",
    "iron": "Metal & hammer",
    "rope": "Rope tightening",
}


@dataclass
class MusicGenResult:
    success: bool
    file_path: str = ""
    duration: float = 0.0
    prompt_used: str = ""
    error: str = ""


def suggest_sfx_for_scene(prompt_text: str) -> list[str]:
    blob = (prompt_text or "").lower()
    found = []
    seen = set()
    for kw, label in SFX_KEYWORD_SUGGESTIONS.items():
        if kw in blob and label not in seen:
            seen.add(label)
            found.append(label)
    return found


class MusicEngineAdapter:
    name: str = "base"

    def is_model_cached(self) -> bool:
        return False

    def generate(self, prompt: str, duration_sec: float, out_wav: str, on_status=None, cancel_check=None) -> str:
        raise NotImplementedError

    def unload(self):
        pass


class TransformersMusicGenAdapter(MusicEngineAdapter):
    name = "musicgen_small"

    def __init__(self):
        self._model = None
        self._processor = None

    def is_model_cached(self) -> bool:
        cache = Path(MUSICGEN_CACHE_DIR)
        if not cache.exists():
            return False
        return any(cache.rglob("*.safetensors")) or any(cache.rglob("*.bin"))

    def _ensure_loaded(self, on_status=None):
        if self._model is not None and self._processor is not None:
            return
        os.makedirs(MUSICGEN_CACHE_DIR, exist_ok=True)
        import torch
        from transformers import AutoProcessor, MusicgenForConditionalGeneration

        if on_status:
            on_status(f"Loading {MUSICGEN_MODEL_ID} into {MUSICGEN_CACHE_DIR}...")
        self._processor = AutoProcessor.from_pretrained(MUSICGEN_MODEL_ID, cache_dir=MUSICGEN_CACHE_DIR)
        self._model = MusicgenForConditionalGeneration.from_pretrained(
            MUSICGEN_MODEL_ID, cache_dir=MUSICGEN_CACHE_DIR
        )
        device = "cuda" if torch.cuda.is_available() else "cpu"
        self._model = self._model.to(device)

    def generate(self, prompt: str, duration_sec: float, out_wav: str, on_status=None, cancel_check=None) -> str:
        import torch
        from services.comfy_client import ComfyClient

        if cancel_check and cancel_check():
            raise RuntimeError("Music generation cancelled.")

        ComfyClient().unload_ollama_vram()
        ComfyClient().free_memory(unload_models=True)
        self._ensure_loaded(on_status=on_status)

        if cancel_check and cancel_check():
            raise RuntimeError("Music generation cancelled.")

        if on_status:
            on_status(f"Generating {duration_sec:.0f}s score with MusicGen...")

        device = next(self._model.parameters()).device
        inputs = self._processor(text=[prompt], padding=True, return_tensors="pt").to(device)
        # MusicGen generates ~50 tokens per second of audio
        max_tokens = max(128, min(1500, int(round(duration_sec * 50))))
        with torch.no_grad():
            audio_values = self._model.generate(**inputs, max_new_tokens=max_tokens)

        sr = int(self._model.config.audio_encoder.sampling_rate)
        audio_np = audio_values[0, 0].detach().cpu().numpy().astype(np.float32)
        Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_wav, audio_np, sr)
        return out_wav

    def unload(self):
        self._model = None
        self._processor = None
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


class MusicGeneratorService:
    """Facade for local music generation."""

    def __init__(self):
        self.adapter = TransformersMusicGenAdapter()

    def is_configured(self) -> bool:
        return self.adapter.is_model_cached()

    def status_summary(self) -> str:
        if self.is_configured():
            return f"Ready ({MUSICGEN_MODEL_ID} cached in {MUSICGEN_CACHE_DIR})"
        return (
            f"Not Downloaded ({MUSICGEN_MODEL_ID} ~1.2 GB will download to {MUSICGEN_CACHE_DIR} on first Generate, "
            "or import audio manually)"
        )

    def build_prompt(
        self,
        prompt: str,
        genre: str = "Cinematic",
        mood: str = "Mysterious",
        instrumentation: str = "",
        tempo: str = "Moderate",
        intensity: str = "Medium",
    ) -> str:
        parts = [p.strip() for p in (prompt, f"{mood} {genre} instrumental score", instrumentation, f"{tempo} tempo", f"{intensity} intensity", "no vocals") if p and p.strip()]
        return ", ".join(parts)

    def generate_music(
        self,
        prompt: str,
        out_wav: str,
        genre: str = "Cinematic",
        mood: str = "Mysterious",
        instrumentation: str = "",
        tempo: str = "Moderate",
        duration_sec: float = 15.0,
        intensity: str = "Medium",
        on_status=None,
        cancel_check=None,
    ) -> MusicGenResult:
        full_prompt = self.build_prompt(prompt, genre, mood, instrumentation, tempo, intensity)
        try:
            path = self.adapter.generate(
                full_prompt,
                duration_sec=duration_sec,
                out_wav=out_wav,
                on_status=on_status,
                cancel_check=cancel_check,
            )
            dur = float(sf.info(path).duration) if os.path.exists(path) else duration_sec
            return MusicGenResult(success=True, file_path=path, duration=round(dur, 2), prompt_used=full_prompt)
        except Exception as exc:
            return MusicGenResult(success=False, prompt_used=full_prompt, error=str(exc))
        finally:
            self.adapter.unload()
