from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.paths import app_data_path, get_config_path, resource_path


ENGINE_CAPABILITIES = {
    "edge_tts": {
        "rate_prosody": True,
        "pitch_prosody": True,
        "pauses": True,
        "voice_cloning": False,
        "multilingual": True,
        "streaming_latency": "low",
    },
    "kokoro_onnx": {
        "rate_prosody": True,
        "pitch_prosody": False,
        "pauses": True,
        "voice_cloning": False,
        "multilingual": True,
        "streaming_latency": "very_low",
    },
    "xtts_v2": {
        "rate_prosody": True,
        "pitch_prosody": False,
        "pauses": True,
        "voice_cloning": True,
        "multilingual": True,
        "streaming_latency": "medium_high",
    },
    "pyttsx3": {
        "rate_prosody": True,
        "pitch_prosody": False,
        "pauses": True,
        "voice_cloning": False,
        "multilingual": False,
        "streaming_latency": "very_low",
    },
}


@dataclass
class VoiceProfile:
    id: str
    name: str
    engine: str  # edge_tts | kokoro_onnx | xtts_v2 | pyttsx3
    voice_id: str = ""
    sample_path: str = ""
    language: str = "en"
    settings: Dict[str, Any] = field(
        default_factory=lambda: {"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0}
    )
    emotion_capabilities: Dict[str, Any] = field(default_factory=dict)
    prosody_config: Dict[str, Any] = field(default_factory=dict)
    is_default: bool = False

    def __post_init__(self):
        if not self.emotion_capabilities:
            self.emotion_capabilities = dict(ENGINE_CAPABILITIES.get(self.engine, {}))


class VoiceProfileManager:
    """
    Manages multiple configurable voice profiles separately from Luna's
    Core Identity, EvolutionEngine, and DynamicState.
    """

    def __init__(self, config_path: Optional[str] = None):
        self._explicit_path = config_path
        self.profiles: Dict[str, VoiceProfile] = {}
        self.load()

    def _read_path(self) -> Path:
        if self._explicit_path:
            return Path(self._explicit_path)
        return get_config_path("config/voice_profiles.json")

    def _write_path(self) -> Path:
        if self._explicit_path:
            return Path(self._explicit_path)
        return app_data_path("config/voice_profiles.json")

    @staticmethod
    def _has_local_kokoro() -> bool:
        try:
            from services.voiceover_service import KOKORO_DIR
            return (
                os.path.exists(os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx"))
                and os.path.exists(os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
            )
        except Exception:
            return False

    def _build_default_profiles(self) -> List[VoiceProfile]:
        kokoro_available = self._has_local_kokoro()
        profiles = [
            VoiceProfile(
                id="kokoro_heart",
                name="Heart (Kokoro Local · US Female)",
                engine="kokoro_onnx",
                voice_id="af_heart",
                language="en-us",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=kokoro_available,
            ),
            VoiceProfile(
                id="kokoro_bella",
                name="Bella (Kokoro Local · US Female)",
                engine="kokoro_onnx",
                voice_id="af_bella",
                language="en-us",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
            VoiceProfile(
                id="kokoro_nicole",
                name="Nicole (Kokoro Local · US Female)",
                engine="kokoro_onnx",
                voice_id="af_nicole",
                language="en-us",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
            VoiceProfile(
                id="kokoro_sarah",
                name="Sarah (Kokoro Local · US Female)",
                engine="kokoro_onnx",
                voice_id="af_sarah",
                language="en-us",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
            VoiceProfile(
                id="kokoro_emma",
                name="Emma (Kokoro Local · UK Female)",
                engine="kokoro_onnx",
                voice_id="bf_emma",
                language="en-gb",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
            VoiceProfile(
                id="edge_ava",
                name="Ava (Edge Neural · Expressive)",
                engine="edge_tts",
                voice_id="en-US-AvaNeural",
                language="en-US",
                settings={"speed": 1.02, "intensity": 0.85, "pitch_offset_hz": 0},
                is_default=not kokoro_available,
            ),
            VoiceProfile(
                id="edge_jenny",
                name="Jenny (Edge Neural · Warm)",
                engine="edge_tts",
                voice_id="en-US-JennyNeural",
                language="en-US",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
            VoiceProfile(
                id="edge_sonia",
                name="Sonia (Edge Neural · Crisp UK)",
                engine="edge_tts",
                voice_id="en-GB-SoniaNeural",
                language="en-GB",
                settings={"speed": 1.0, "intensity": 0.8, "pitch_offset_hz": 0},
                is_default=False,
            ),
        ]

        # Dynamically register any .wav voice samples in audio/voices/ without hardcoding one
        voices_dir = resource_path("audio/voices")
        if voices_dir.exists():
            for wav in sorted(voices_dir.glob("*.wav")):
                pid = f"xtts_{wav.stem.lower().replace(' ', '_')}"
                profiles.append(
                    VoiceProfile(
                        id=pid,
                        name=f"{wav.stem} (XTTS v2 Clone)",
                        engine="xtts_v2",
                        voice_id=wav.stem,
                        sample_path=f"audio/voices/{wav.name}",
                        language="en",
                        settings={"speed": 1.0, "intensity": 0.7, "pitch_offset_hz": 0},
                        is_default=False,
                    )
                )

        profiles.append(
            VoiceProfile(
                id="pyttsx3_local",
                name="System Offline (pyttsx3)",
                engine="pyttsx3",
                voice_id="default",
                language="en",
                settings={"speed": 1.0, "intensity": 0.5, "pitch_offset_hz": 0},
                is_default=False,
            )
        )
        return profiles

    def load(self) -> None:
        self.profiles = {}
        rpath = self._read_path()
        if rpath.exists():
            try:
                raw = json.loads(rpath.read_text(encoding="utf-8"))
                for item in raw.get("profiles", []):
                    vp = VoiceProfile(**item)
                    self.profiles[vp.id] = vp
            except Exception:
                self.profiles = {}

        if not self.profiles:
            for vp in self._build_default_profiles():
                self.profiles[vp.id] = vp
            self.save()
        else:
            # Ensure newly added Kokoro & local .wav samples are discoverable
            for vp in self._build_default_profiles():
                if vp.engine == "kokoro_onnx" and vp.id not in self.profiles:
                    self.profiles[vp.id] = vp
            voices_dir = resource_path("audio/voices")
            if voices_dir.exists():
                for wav in sorted(voices_dir.glob("*.wav")):
                    pid = f"xtts_{wav.stem.lower().replace(' ', '_')}"
                    if pid not in self.profiles:
                        self.profiles[pid] = VoiceProfile(
                            id=pid,
                            name=f"{wav.stem} (XTTS v2 Clone)",
                            engine="xtts_v2",
                            voice_id=wav.stem,
                            sample_path=f"audio/voices/{wav.name}",
                            language="en",
                        )

    def save(self) -> None:
        wpath = self._write_path()
        wpath.parent.mkdir(parents=True, exist_ok=True)
        payload = {"profiles": [asdict(p) for p in self.profiles.values()]}
        wpath.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def list_profiles(self) -> List[VoiceProfile]:
        return list(self.profiles.values())

    def get_profile(self, profile_id: str) -> Optional[VoiceProfile]:
        return self.profiles.get(profile_id)

    def get_default_profile(self) -> VoiceProfile:
        for p in self.profiles.values():
            if p.is_default:
                return p
        return next(iter(self.profiles.values()))

    def set_default(self, profile_id: str) -> bool:
        if profile_id not in self.profiles:
            return False
        for pid, p in self.profiles.items():
            p.is_default = (pid == profile_id)
        self.save()
        return True

    def add_profile(self, profile: VoiceProfile) -> VoiceProfile:
        if profile.is_default:
            for p in self.profiles.values():
                p.is_default = False
        self.profiles[profile.id] = profile
        self.save()
        return profile

    def remove_profile(self, profile_id: str) -> bool:
        if profile_id not in self.profiles or len(self.profiles) <= 1:
            return False
        was_default = self.profiles[profile_id].is_default
        del self.profiles[profile_id]
        if was_default:
            first = next(iter(self.profiles.values()))
            first.is_default = True
        self.save()
        return True
