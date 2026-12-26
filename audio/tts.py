import asyncio
import os
import queue
import tempfile
import threading
import time
import uuid
from typing import Any, Optional, Tuple

import av
import edge_tts
import numpy as np
import sounddevice as sd
import soundfile as sf

from audio.speech_prep import (
    EMOTION_PROSODY_MAP,
    PreparedSpeechSegment,
    REGISTER_PROSODY_MAP,
    SpeechPrepPipeline,
)
from audio.voice_profiles import VoiceProfile, VoiceProfileManager
from utils.logger import get_logger
from utils.paths import is_frozen, resource_path

_log = get_logger("tts")


def _use_isolated_tts_worker() -> bool:
    """Use isolated TTS worker processes in frozen builds or when explicitly enabled."""
    return is_frozen() or os.environ.get("LUNA_USE_TTS_WORKER", "").strip() == "1"


def _compute_edge_prosody(
    emotion: str = "neutral",
    register: str = "casual",
    intensity: float = 0.8,
    speed: float = 1.0,
    pitch_offset_hz: int = 0,
) -> Tuple[str, str]:
    er, ep, _ = EMOTION_PROSODY_MAP.get(emotion, (0, 0, 0.24))
    rr, rp = REGISTER_PROSODY_MAP.get(register, (0, 0))
    rate_pct = int(round((er + rr) * intensity + (speed - 1.0) * 100))
    pitch_hz = int(round((ep + rp) * intensity + pitch_offset_hz))
    rate_pct = max(-35, min(35, rate_pct))
    pitch_hz = max(-15, min(15, pitch_hz))
    return f"{rate_pct:+d}%", f"{pitch_hz:+d}Hz"


AUDITION_SAMPLE_TEXT = (
    "Wait, really? That's actually fascinating. I didn't expect things to turn out this way, "
    "but now I'm curious to know more. Tell me what happened next, because I definitely want "
    "to hear the rest of the story."
)

_SHARED_XTTS_LOCK = threading.Lock()
_SHARED_XTTS = None
_SHARED_SPEAKER_LATENTS: dict[tuple[str, float], tuple[object, object]] = {}
_SHARED_AUDITION_PCM_CACHE: dict[tuple[str, str], tuple[np.ndarray, int]] = {}


def _resolve_local_xtts_dir() -> str | None:
    """Locate a locally cached Coqui XTTS v2 model directory to avoid redundant Hub fetches."""
    try:
        from services.model_manager import resolve_existing_xtts_dir
        found = resolve_existing_xtts_dir()
        if found is not None:
            return str(found)
    except Exception:
        pass
    candidates: list[str] = []
    tts_home = os.environ.get("TTS_HOME", "").strip()
    if tts_home:
        candidates.append(os.path.join(tts_home, "tts_models--multilingual--multi-dataset--xtts_v2"))
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(os.path.join(local_app, "tts", "tts_models--multilingual--multi-dataset--xtts_v2"))
    candidates.append(os.path.expanduser("~/.local/share/tts/tts_models--multilingual--multi-dataset--xtts_v2"))
    for d in candidates:
        if (
            os.path.isdir(d)
            and os.path.isfile(os.path.join(d, "model.pth"))
            and os.path.isfile(os.path.join(d, "config.json"))
        ):
            return d
    return None


class TextToSpeech:
    """
    Non-blocking, interruptible, multi-engine, emotion-aware TTS.
    Routes through VoiceProfileManager + SpeechPrepPipeline so voice identity
    is configurable and decoupled from Luna's personality.
    """

    def __init__(
        self,
        voice: str = "en-US-AvaNeural",
        voice_sample: str = "",
        use_voice_cloning: bool = False,
        speaking_speed: float = 1.0,
        expressive_intensity: float = 0.8,
        profile_manager: Optional[VoiceProfileManager] = None,
    ):
        self.profile_manager = profile_manager or VoiceProfileManager()
        self.active_profile: VoiceProfile = self.profile_manager.get_default_profile()

        # Optional explicit overrides for backwards compatibility
        self.voice = voice or self.active_profile.voice_id or "en-US-AvaNeural"
        self.use_voice_cloning = bool(use_voice_cloning)
        self.speaking_speed = float(speaking_speed)
        self.expressive_intensity = float(expressive_intensity)
        if voice_sample:
            resolved_sample = voice_sample if os.path.exists(voice_sample) else str(resource_path(voice_sample))
            self.voice_sample = resolved_sample if os.path.exists(resolved_sample) else None
        else:
            self.voice_sample = self._resolve_sample(self.active_profile.sample_path)

        self._xtts = None
        self._kokoro = None
        self._stop_event = threading.Event()
        self._done_event = threading.Event()
        self._done_event.set()
        self._tts_lock = threading.Lock()

    def warm(self) -> None:
        """Pre-load the active local TTS model (e.g. Kokoro ONNX or XTTS) in background."""
        try:
            if _use_isolated_tts_worker() and self.active_profile.engine in ("kokoro_onnx", "xtts_v2"):
                from audio.tts_worker_client import get_tts_worker
                get_tts_worker(self.active_profile.engine).warm()
                return
            if self.active_profile.engine == "kokoro_onnx":
                m, v = self._find_kokoro_files()
                if m and v and self._kokoro is None:
                    from kokoro_onnx import Kokoro
                    self._kokoro = Kokoro(m, v)
        except Exception as exc:
            _log.warning("TTS warm failed (%s): %s", self.active_profile.engine, exc)

    @staticmethod
    def _resolve_sample(sample_path: str) -> Optional[str]:
        if not sample_path:
            return None
        resolved = sample_path if os.path.exists(sample_path) else str(resource_path(sample_path))
        return resolved if os.path.exists(resolved) else None

    def set_active_profile(self, profile_id: str) -> bool:
        prof = self.profile_manager.get_profile(profile_id)
        if prof is None:
            return False
        self.active_profile = prof
        self.profile_manager.set_default(profile_id)
        self.voice = prof.voice_id or self.voice
        self.use_voice_cloning = (prof.engine == "xtts_v2")
        self.voice_sample = self._resolve_sample(prof.sample_path)
        self.speaking_speed = float(prof.settings.get("speed", 1.0))
        self.expressive_intensity = float(prof.settings.get("intensity", 0.8))
        return True

    def get_active_profile(self) -> VoiceProfile:
        return self.active_profile

    def _unpack_segment(self, item: Any) -> PreparedSpeechSegment:
        if isinstance(item, PreparedSpeechSegment):
            return item
        if isinstance(item, str):
            _, segs = SpeechPrepPipeline.prepare(
                item,
                base_speed=self.speaking_speed,
                intensity=self.expressive_intensity,
                pitch_offset_hz=int(self.active_profile.settings.get("pitch_offset_hz", 0)),
                engine_capabilities=self.active_profile.emotion_capabilities,
            )
            return segs[0] if segs else PreparedSpeechSegment(text=item.strip())

        text = str(getattr(item, "text", "") or "").strip()
        emotion = str(getattr(item, "emotion", "neutral") or "neutral")
        register = str(getattr(item, "register", "casual") or "casual")
        pause_after = float(getattr(item, "pause_after", 0.24) or 0.24)
        rate_str, pitch_str = _compute_edge_prosody(
            emotion=emotion,
            register=register,
            intensity=self.expressive_intensity,
            speed=self.speaking_speed,
            pitch_offset_hz=int(self.active_profile.settings.get("pitch_offset_hz", 0)),
        )
        rate_pct = int(rate_str.replace("%", ""))
        pitch_hz = int(pitch_str.replace("Hz", ""))
        speed_factor = max(0.75, min(1.35, self.speaking_speed + rate_pct * 0.004))
        return PreparedSpeechSegment(
            text=text,
            emotion=emotion,
            register=register,
            pause_after=max(0.0, min(1.0, pause_after)),
            rate_pct=rate_pct,
            pitch_hz=pitch_hz,
            speed_factor=round(speed_factor, 3),
        )

    @staticmethod
    def _find_kokoro_files() -> Tuple[Optional[str], Optional[str]]:
        from services.voiceover_service import KOKORO_DIR
        candidates = [
            KOKORO_DIR,
            str(resource_path("audio/models")),
        ]
        for base in candidates:
            m = os.path.join(base, "kokoro-v1.0.onnx")
            v = os.path.join(base, "voices-v1.0.bin")
            if os.path.exists(m) and os.path.exists(v):
                return m, v
        return None, None

    def _kokoro_blended_style(self, base_voice: str, emotion: str, intensity: float = 0.8):
        """
        Blend Kokoro style vectors per emotion so vocal timbre shifts naturally
        while preserving the base voice identity.
        """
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

    def _try_kokoro(self, seg: PreparedSpeechSegment):
        if _use_isolated_tts_worker():
            try:
                from audio.tts_worker_client import get_tts_worker
                voice_name = self.active_profile.voice_id or "af_heart"
                lang = self.active_profile.language or "en-us"
                intensity = float(self.active_profile.settings.get("intensity", self.expressive_intensity))
                return get_tts_worker("kokoro_onnx").synthesize(
                    text=seg.text,
                    voice_id=voice_name,
                    language=lang,
                    speed=seg.speed_factor,
                    emotion=seg.emotion,
                    intensity=intensity,
                )
            except Exception as e:
                _log.warning("Kokoro worker error (%s), falling back.", e)
                return None

        model_path, voices_path = self._find_kokoro_files()
        if not model_path or not voices_path:
            return None
        try:
            from kokoro_onnx import Kokoro
            if self._kokoro is None:
                self._kokoro = Kokoro(model_path, voices_path)
            voice_name = self.active_profile.voice_id or "af_heart"
            lang = self.active_profile.language or "en-us"
            intensity = float(self.active_profile.settings.get("intensity", self.expressive_intensity))
            style_vec = self._kokoro_blended_style(voice_name, seg.emotion, intensity)
            samples, sr = self._kokoro.create(
                seg.text,
                voice=style_vec,
                speed=seg.speed_factor,
                lang=lang,
            )
            arr = np.asarray(samples, dtype=np.float32)
            # Trim excess leading/trailing silence so sentence transitions feel natural
            nz = np.where(np.abs(arr) > 0.003)[0]
            if len(nz) > 0:
                pad = int(sr * 0.04)
                arr = arr[max(0, nz[0] - pad):min(len(arr), nz[-1] + pad)]
            return arr, int(sr)
        except Exception as e:
            print(f"Kokoro ONNX error ({e}), falling back.")
            return None

    def _get_or_load_xtts(self):
        global _SHARED_XTTS
        if self._xtts is not None:
            return self._xtts
        with _SHARED_XTTS_LOCK:
            if _SHARED_XTTS is not None:
                self._xtts = _SHARED_XTTS
                return self._xtts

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

            hw_device = "cuda" if torch.cuda.is_available() else "cpu"
            local_dir = _resolve_local_xtts_dir()
            if local_dir:
                prev_offline = os.environ.get("HF_HUB_OFFLINE")
                os.environ["HF_HUB_OFFLINE"] = "1"
                try:
                    _SHARED_XTTS = TTS(
                        model_path=local_dir,
                        config_path=os.path.join(local_dir, "config.json"),
                        progress_bar=False,
                    ).to(hw_device)
                finally:
                    if prev_offline is None:
                        os.environ.pop("HF_HUB_OFFLINE", None)
                    else:
                        os.environ["HF_HUB_OFFLINE"] = prev_offline
            else:
                _SHARED_XTTS = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(hw_device)

            self._xtts = _SHARED_XTTS
            return self._xtts

    def _try_xtts(self, seg: PreparedSpeechSegment, out_wav: str) -> bool:
        sample = self.voice_sample or self._resolve_sample(self.active_profile.sample_path)
        if not sample:
            return False
        try:
            xtts = self._get_or_load_xtts()
            lang = self.active_profile.language[:2] or "en"

            # Fast path: reuse cached speaker conditioning latents when available
            synthesizer = getattr(xtts, "synthesizer", None)
            xtts_model = getattr(synthesizer, "tts_model", None) if synthesizer is not None else None
            if xtts_model is not None and hasattr(xtts_model, "get_conditioning_latents") and hasattr(xtts_model, "inference"):
                abs_sample = os.path.abspath(sample)
                mtime = os.path.getmtime(abs_sample) if os.path.exists(abs_sample) else 0.0
                cache_key = (abs_sample, mtime)
                latents = _SHARED_SPEAKER_LATENTS.get(cache_key)
                if latents is None:
                    latents = xtts_model.get_conditioning_latents(audio_path=[abs_sample])
                    _SHARED_SPEAKER_LATENTS[cache_key] = latents
                gpt_cond_latent, speaker_embedding = latents
                out = xtts_model.inference(
                    text=seg.text,
                    language=lang,
                    gpt_cond_latent=gpt_cond_latent,
                    speaker_embedding=speaker_embedding,
                    speed=seg.speed_factor,
                )
                wav_arr = np.asarray(out["wav"], dtype=np.float32)
                sf.write(out_wav, wav_arr, 24000)
                return os.path.exists(out_wav)

            xtts.tts_to_file(
                text=seg.text,
                speaker_wav=sample,
                language=lang,
                file_path=out_wav,
                speed=seg.speed_factor,
            )
            return os.path.exists(out_wav)
        except Exception as e:
            print(f"XTTS error ({e}), falling back.")
            return False

    def _try_edge_tts(self, seg: PreparedSpeechSegment, out_mp3: str):
        voice_id = self.active_profile.voice_id if self.active_profile.engine == "edge_tts" else self.voice
        _fallback_voice_map = {
            "af_heart": "en-US-AvaNeural",
            "af_bella": "en-US-JennyNeural",
            "af_nicole": "en-US-MichelleNeural",
            "af_sarah": "en-US-AriaNeural",
            "bf_emma": "en-GB-SoniaNeural",
            "Maddie": "en-US-AriaNeural",
            "Starling": "en-US-JennyNeural",
            "default": "en-US-AvaNeural",
        }
        if not voice_id or voice_id in _fallback_voice_map:
            voice_id = _fallback_voice_map.get(voice_id or "default", "en-US-AvaNeural")
        rate_str = f"{seg.rate_pct:+d}%"
        pitch_str = f"{seg.pitch_hz:+d}Hz"

        async def generate():
            communicate = edge_tts.Communicate(seg.text, voice_id, rate=rate_str, pitch=pitch_str)
            await communicate.save(out_mp3)

        asyncio.run(generate())
        if self._stop_event.is_set() or not os.path.exists(out_mp3):
            return None

        container = av.open(out_mp3)
        stream = container.streams.audio[0]
        sample_rate = stream.rate
        frames = []
        for frame in container.decode(stream):
            arr = frame.to_ndarray()
            if arr.ndim == 2:
                arr = arr.T
            frames.append(arr.astype(np.float32))
        container.close()
        if not frames:
            return None
        audio = np.concatenate(frames, axis=0)
        if audio.ndim == 2:
            audio = audio.squeeze(axis=1) if audio.shape[1] == 1 else audio.mean(axis=1)
        max_val = np.max(np.abs(audio))
        if max_val > 1.0:
            audio = audio / max_val
        return audio.astype(np.float32), sample_rate

    def _try_pyttsx3_pcm(self, text: str, speed_factor: float = 1.0):
        wav_path = None
        try:
            import pyttsx3
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                wav_path = tmp.name
            engine = pyttsx3.init()
            voices = engine.getProperty("voices") or []
            for v in voices:
                name = (getattr(v, "name", "") or "").lower()
                if "zira" in name or "female" in name or "hazel" in name:
                    engine.setProperty("voice", v.id)
                    break
            engine.setProperty("rate", int(180 * speed_factor))
            engine.save_to_file(text, wav_path)
            engine.runAndWait()
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 44:
                audio, sr = sf.read(wav_path, dtype="float32")
                if audio.ndim == 2:
                    audio = audio.squeeze(axis=1) if audio.shape[1] == 1 else audio.mean(axis=1)
                return audio.astype(np.float32), int(sr)
        except Exception as e:
            print(f"pyttsx3 PCM error: {e}")
        finally:
            if wav_path and os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except Exception:
                    pass
        return None

    def _speak_pyttsx3(self, text: str, speed_factor: float = 1.0):
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty("voices") or []
            for v in voices:
                name = (getattr(v, "name", "") or "").lower()
                if "zira" in name or "female" in name or "hazel" in name:
                    engine.setProperty("voice", v.id)
                    break
            engine.setProperty("rate", int(180 * speed_factor))
            engine.say(text)
            engine.runAndWait()
        except Exception as e:
            print(f"Fallback TTS error: {e}")

    def _synthesize_to_pcm(
        self,
        text_or_seg: Any,
        emotion: str = "neutral",
        register: str = "casual",
    ):
        seg = (
            text_or_seg
            if isinstance(text_or_seg, PreparedSpeechSegment)
            else self._unpack_segment(text_or_seg)
        )
        if not seg.text:
            return None

        tmp_dir = tempfile.gettempdir()
        filename = os.path.join(tmp_dir, f"luna_tts_{uuid.uuid4().hex}.mp3")
        wav_file = os.path.join(tmp_dir, f"luna_tts_{uuid.uuid4().hex}.wav")
        engine_name = self.active_profile.engine

        try:
            if engine_name == "pyttsx3":
                return None

            if engine_name == "kokoro_onnx":
                pcm = self._try_kokoro(seg)
                if pcm is not None:
                    return pcm
                # Fallback to edge_tts if kokoro model files are absent
                return self._try_edge_tts(seg, filename)

            if engine_name == "xtts_v2" or self.use_voice_cloning:
                if _use_isolated_tts_worker():
                    sample = self.voice_sample or self._resolve_sample(self.active_profile.sample_path)
                    if sample:
                        try:
                            from audio.tts_worker_client import get_tts_worker
                            return get_tts_worker("xtts_v2").synthesize(
                                text=seg.text,
                                voice_id=self.active_profile.voice_id or "",
                                language=self.active_profile.language or "en",
                                speed=seg.speed_factor,
                                emotion=seg.emotion,
                                intensity=float(self.active_profile.settings.get("intensity", self.expressive_intensity)),
                                sample_path=os.path.abspath(sample),
                            )
                        except Exception as e:
                            _log.warning("XTTS worker error (%s), falling back.", e)
                elif self._try_xtts(seg, wav_file):
                    audio, sample_rate = sf.read(wav_file, dtype="float32")
                    return audio, sample_rate
                return self._try_edge_tts(seg, filename)

            # Default primary: edge_tts with per-sentence rate/pitch prosody
            return self._try_edge_tts(seg, filename)
        except Exception as e:
            print(f"TTS synthesis fallback ({e}), using offline TTS.")
            return None
        finally:
            for p in (filename, wav_file):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass

    def _play_pcm_interruptible(
        self,
        audio: np.ndarray,
        sample_rate: int,
        on_audio_frame=None,
        on_progress=None,
    ) -> bool:
        sd.play(audio, samplerate=sample_rate)
        total_samples = len(audio)
        duration = total_samples / float(max(1, sample_rate))
        start_t = time.monotonic()
        deadline = start_t + duration + 0.25
        hop = max(256, int(sample_rate * 0.03))
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                try:
                    sd.stop()
                except Exception:
                    pass
                return False
            elapsed = time.monotonic() - start_t
            if on_progress is not None and duration > 0:
                try:
                    on_progress(min(1.0, elapsed / duration))
                except Exception:
                    pass
            if on_audio_frame is not None:
                idx = min(total_samples, int(elapsed * sample_rate))
                chunk = audio[idx:min(total_samples, idx + hop)]
                if len(chunk) > 0:
                    try:
                        on_audio_frame(chunk, sample_rate)
                    except Exception:
                        pass
            stream = sd.get_stream()
            if stream is not None and not stream.active:
                break
            self._stop_event.wait(0.03)
        if self._stop_event.is_set():
            try:
                sd.stop()
            except Exception:
                pass
            return False
        if on_progress is not None:
            try:
                on_progress(1.0)
            except Exception:
                pass
        return True

    def _play_text(self, item: Any):
        seg = self._unpack_segment(item)
        if not seg.text:
            return
        pcm = self._synthesize_to_pcm(seg)
        if self._stop_event.is_set():
            return
        if pcm is not None:
            audio, sample_rate = pcm
            self._play_pcm_interruptible(audio, sample_rate)
        else:
            with self._tts_lock:
                self._speak_pyttsx3(seg.text, speed_factor=seg.speed_factor)

    def speak(self, text: Any, wait: bool = False):
        seg = self._unpack_segment(text)
        if not seg.text:
            return
        self._stop_event.clear()
        self._done_event.clear()

        def run():
            try:
                self._play_text(seg)
            finally:
                self._done_event.set()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        if wait:
            self._done_event.wait()

    def stop_audition(self) -> None:
        self.stop()

    def audition_profile(self, profile_id: str, sample_text: str = "", on_state=None) -> bool:
        prof = self.profile_manager.get_profile(profile_id)
        if prof is None:
            return False
        text = sample_text or AUDITION_SAMPLE_TEXT
        self.stop()
        self._stop_event.clear()

        def _notify(st: str):
            if on_state is not None:
                try:
                    on_state(st)
                except Exception:
                    pass

        def _run():
            _notify("loading")
            try:
                cache_key = (prof.id, text)
                pcm = _SHARED_AUDITION_PCM_CACHE.get(cache_key)
                if pcm is None:
                    # Synthesize for target profile without mutating active_profile
                    prev_prof = self.active_profile
                    prev_voice = self.voice
                    prev_sample = self.voice_sample
                    prev_cloning = self.use_voice_cloning
                    try:
                        self.active_profile = prof
                        self.voice = prof.voice_id or self.voice
                        self.use_voice_cloning = (prof.engine == "xtts_v2")
                        self.voice_sample = self._resolve_sample(prof.sample_path)
                        if prof.engine == "pyttsx3":
                            pcm = self._try_pyttsx3_pcm(text, speed_factor=self.speaking_speed)
                            if pcm is not None and not self._stop_event.is_set():
                                _SHARED_AUDITION_PCM_CACHE[cache_key] = pcm
                            elif not self._stop_event.is_set():
                                _notify("playing")
                                self._speak_pyttsx3(text, speed_factor=self.speaking_speed)
                                _notify("idle")
                                return
                        else:
                            _, segs = SpeechPrepPipeline.prepare(
                                text,
                                base_speed=self.speaking_speed,
                                intensity=self.expressive_intensity,
                                pitch_offset_hz=int(prof.settings.get("pitch_offset_hz", 0)),
                                engine_capabilities=prof.emotion_capabilities,
                            )
                            if not segs:
                                segs = [PreparedSpeechSegment(text=text)]
                            chunks = []
                            out_sr = 24000
                            for seg in segs:
                                if self._stop_event.is_set():
                                    break
                                seg_pcm = self._synthesize_to_pcm(seg)
                                if seg_pcm is None:
                                    continue
                                arr, sr = seg_pcm
                                out_sr = sr
                                arr = np.asarray(arr, dtype=np.float32)
                                if arr.ndim == 2:
                                    arr = arr.squeeze(axis=1) if arr.shape[1] == 1 else arr.mean(axis=1)
                                elif arr.ndim > 2:
                                    arr = arr.reshape(-1)
                                chunks.append(arr)
                                pause_samples = int(max(0.0, float(getattr(seg, "pause_after", 0.22))) * sr)
                                if pause_samples > 0:
                                    chunks.append(np.zeros(pause_samples, dtype=np.float32))
                            if chunks and not self._stop_event.is_set():
                                pcm = (np.concatenate(chunks), out_sr)
                                _SHARED_AUDITION_PCM_CACHE[cache_key] = pcm
                    finally:
                        self.active_profile = prev_prof
                        self.voice = prev_voice
                        self.voice_sample = prev_sample
                        self.use_voice_cloning = prev_cloning

                if self._stop_event.is_set() or pcm is None:
                    _notify("idle")
                    return
                _notify("playing")
                audio, sr = pcm
                self._play_pcm_interruptible(audio, sr)
            except Exception:
                _notify("error")
                return
            _notify("idle")

        threading.Thread(target=_run, daemon=True).start()
        return True

    def create_session(self, on_audio_frame=None, on_playback_caption=None):
        self._stop_event.clear()
        text_q: queue.Queue = queue.Queue()
        audio_q: queue.Queue = queue.Queue(maxsize=4)
        tts_ref = self

        state = {
            "spoken": [],
            "current": "",
            "interrupted": False,
        }
        state_lock = threading.Lock()

        def _synth_worker():
            while True:
                item = text_q.get()
                if item is None or tts_ref._stop_event.is_set():
                    audio_q.put(None)
                    return
                seg = tts_ref._unpack_segment(item)
                if not seg.text:
                    continue
                pcm = tts_ref._synthesize_to_pcm(seg)
                if tts_ref._stop_event.is_set():
                    audio_q.put(None)
                    return
                audio_q.put((seg, pcm))

        def _play_worker():
            while True:
                item = audio_q.get()
                if item is None or tts_ref._stop_event.is_set():
                    return
                seg, pcm = item
                with state_lock:
                    state["current"] = seg.text

                words = seg.text.split()

                def _emit_progress(pct: float):
                    if on_playback_caption is None or not words:
                        return
                    count = max(1, int(round(len(words) * max(0.0, min(1.0, pct)))))
                    cur_partial = " ".join(words[:count])
                    with state_lock:
                        prefix = " ".join(state["spoken"]).strip()
                    full = f"{prefix} {cur_partial}".strip() if prefix else cur_partial
                    try:
                        on_playback_caption(full)
                    except Exception:
                        pass

                completed = True
                if pcm is not None:
                    audio, sr = pcm
                    completed = tts_ref._play_pcm_interruptible(
                        audio,
                        sr,
                        on_audio_frame=on_audio_frame,
                        on_progress=_emit_progress,
                    )
                else:
                    _emit_progress(1.0)
                    with tts_ref._tts_lock:
                        if not tts_ref._stop_event.is_set():
                            tts_ref._speak_pyttsx3(seg.text, speed_factor=seg.speed_factor)
                        else:
                            completed = False

                if completed and not tts_ref._stop_event.is_set():
                    with state_lock:
                        state["spoken"].append(seg.text)
                        state["current"] = ""
                    if seg.pause_after > 0:
                        tts_ref._stop_event.wait(seg.pause_after)
                else:
                    with state_lock:
                        state["interrupted"] = True
                    return

        st = threading.Thread(target=_synth_worker, daemon=True)
        pt = threading.Thread(target=_play_worker, daemon=True)
        st.start()
        pt.start()

        class _Session:
            def push(self_sess, segment_or_text: Any):
                if tts_ref._stop_event.is_set():
                    return
                seg = tts_ref._unpack_segment(segment_or_text)
                if seg.text:
                    text_q.put(seg)

            def interrupt(self_sess):
                with state_lock:
                    state["interrupted"] = True
                tts_ref.stop()
                for q in (text_q, audio_q):
                    while not q.empty():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            break
                text_q.put(None)
                audio_q.put(None)

            def get_interruption_context(self_sess) -> Tuple[str, str]:
                with state_lock:
                    spoken = " ".join(state["spoken"]).strip()
                    cur = state["current"].strip()
                    tail = " ".join(cur.split()[-8:]) if cur else ""
                    return spoken, tail

            def was_interrupted(self_sess) -> bool:
                with state_lock:
                    return state["interrupted"]

            def finish(self_sess):
                text_q.put(None)
                pt.join()

        return _Session()

    def wait_until_done(self, timeout: float = None):
        self._done_event.wait(timeout=timeout)

    def stop(self):
        self._stop_event.set()
        self._done_event.set()
        try:
            sd.stop()
        except Exception:
            pass
