from collections import deque
import os
import re
import threading
import time
from typing import Callable, Optional

import numpy as np
import sounddevice as sd

from audio.audio_capture import MIC_OWNERSHIP
from utils.logger import get_logger
from utils.paths import is_frozen

_log = get_logger("stt")


def _use_isolated_stt_worker() -> bool:
    """Use isolated STT worker process in frozen builds or when explicitly enabled."""
    return is_frozen() or os.environ.get("LUNA_USE_STT_WORKER", "").strip() == "1"

_UNFINISHED_TAIL_RE = re.compile(
    r"(?:\b(and|but|so|because|or|if|when|wait|uh|um|like|that|to)\s*$|\.\.\.$|—$)",
    re.IGNORECASE,
)


class SpeechToText:
    """
    Real-time microphone STT using faster-whisper + Silero VAD (ONNX) with
    pre-speech ring buffer, streaming partial transcription, unfinished-sentence
    grace windows, and barge-in speech detection.
    """

    def __init__(
        self,
        model_size: str = "base",
        device=None,
        vad_threshold: float = 0.45,
        energy_threshold: float = 0.012,
        speaking_speed_grace: float = 0.35,
        language: Optional[str] = "en",
    ):
        self._model_size = model_size
        self._use_worker = _use_isolated_stt_worker()
        self.model = None
        if self._use_worker:
            from audio.tts_worker_client import get_tts_worker
            get_tts_worker("faster_whisper").warm(timeout=60.0, model_size=model_size)
        else:
            from faster_whisper import WhisperModel
            hw_device = "cpu"
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    hw_device = "cuda"
            except Exception:
                pass
            compute_type = "float16" if hw_device == "cuda" else "int8"
            self.model = WhisperModel(model_size, device=hw_device, compute_type=compute_type)
        self.device = device
        self.vad_threshold = float(vad_threshold)
        self.energy_threshold = float(energy_threshold)
        self.unfinished_grace_sec = float(speaking_speed_grace)
        self.language = self._normalize_language(language)
        self._vad_model = None
        self._vad_lock = threading.Lock()
        self._carry_text = ""

    @staticmethod
    def _normalize_language(language: Optional[str]) -> Optional[str]:
        val = (language or "").strip().lower()
        if not val or val == "auto":
            return None
        return val

    def set_language(self, language: Optional[str]) -> None:
        self.language = self._normalize_language(language)

    def _get_vad(self):
        if self._vad_model is not None:
            return self._vad_model
        with self._vad_lock:
            if self._vad_model is None:
                if is_frozen():
                    self._vad_model = False
                else:
                    try:
                        from faster_whisper.vad import get_vad_model
                        self._vad_model = get_vad_model()
                    except Exception as e:
                        _log.warning("Silero VAD unavailable (%s), falling back to RMS VAD.", e)
                        self._vad_model = False
        return self._vad_model if self._vad_model is not False else None

    def _is_speech_frame(self, frame_512: np.ndarray, vad_state=None) -> tuple[bool, object]:
        """
        Evaluate a 512-sample (32ms @ 16kHz) float32 mono frame using Silero VAD
        when available, gated by a minimal energy floor to reject dead-mic hum.
        """
        rms = float(np.sqrt(np.mean(frame_512 ** 2)))
        if rms < self.energy_threshold * 0.4:
            return False, vad_state

        vad = self._get_vad()
        if vad is not None:
            try:
                # SileroVADModel.__call__ accepts (audio_1d, ...) or (batch, state)
                # Depending on faster-whisper version, use model.model or direct call
                inp = frame_512.astype(np.float32)
                if hasattr(vad, "audio_probability"):
                    prob = float(vad.audio_probability(inp))
                    return prob >= self.vad_threshold, vad_state
                probs = vad(inp[None, :])
                prob = float(np.max(probs))
                return prob >= self.vad_threshold, vad_state
            except Exception:
                pass

        return rms > self.energy_threshold, vad_state

    def _is_hallucination(self, text: str) -> bool:
        if not text:
            return True
        if self.language == "en":
            ascii_chars = sum(1 for c in text if ord(c) < 128)
            if ascii_chars / max(1, len(text)) < 0.7:
                return True
        if re.search(r"(.{2,6})\1{4,}", text):
            return True
        return False

    def _transcribe_audio(self, audio: np.ndarray) -> str:
        if self._use_worker:
            from audio.tts_worker_client import get_tts_worker
            text = get_tts_worker("faster_whisper").transcribe(
                audio,
                model_size=self._model_size,
                language=self.language,
            )
            if self._is_hallucination(text):
                return ""
            return text

        kwargs = {
            "beam_size": 1,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "initial_prompt": "Luna, weather, calendar, drive, gmail, tasks, timer, open, search.",
        }
        if self.language is not None:
            kwargs["language"] = self.language
        segments, _ = self.model.transcribe(audio, **kwargs)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        if self._is_hallucination(text):
            return ""
        return text

    def clear_carry(self) -> None:
        self._carry_text = ""

    def listen(
        self,
        duration: float = 12.0,
        silence_duration: float = 0.48,
        energy_threshold: Optional[float] = None,
        on_partial: Optional[Callable[[str], None]] = None,
        on_audio_frame: Optional[Callable[[np.ndarray, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        initial_audio: Optional[np.ndarray] = None,
    ) -> str:
        """
        Listen for a single utterance using Silero VAD with pre-roll buffering,
        streaming partial transcription, and unfinished-sentence grace extension.
        """
        if energy_threshold is not None:
            self.energy_threshold = float(energy_threshold)

        fs = 16000
        block_samples = 512  # 32 ms frames (optimal for Silero VAD @ 16kHz)
        block_duration = block_samples / fs

        try:
            sd.stop()
        except Exception:
            pass

        pre_roll = deque(maxlen=10)  # ~320 ms pre-speech ring buffer
        chunks = []
        speech_started = False
        consecutive_speech = 0
        silent_blocks = 0
        base_silent_blocks = max(1, int(silence_duration / block_duration))
        grace_blocks = int(self.unfinished_grace_sec / block_duration)
        max_silent_blocks = base_silent_blocks
        max_blocks = max(1, int(duration / block_duration))

        last_partial_time = time.monotonic()
        last_partial_text = ""
        vad_state = None

        # Seed with buffered pre/post-wake audio so command start is not lost
        if initial_audio is not None and len(initial_audio) > 0:
            buf = np.asarray(initial_audio, dtype=np.float32).reshape(-1)
            for pos in range(0, len(buf) - block_samples + 1, block_samples):
                blk = buf[pos : pos + block_samples].copy()
                is_sp, vad_state = self._is_speech_frame(blk, vad_state)
                if is_sp:
                    consecutive_speech += 1
                    if not speech_started and consecutive_speech >= 2:
                        speech_started = True
                        chunks.extend(list(pre_roll))
                    if speech_started:
                        chunks.append(blk)
                    else:
                        pre_roll.append(blk)
                elif speech_started:
                    chunks.append(blk)
                else:
                    pre_roll.append(blk)

        if not MIC_OWNERSHIP.acquire("stt_listen", timeout=2.5):
            print("Microphone ownership busy; cannot start STT.listen.")
            return ""

        print("Listening...")
        try:
            with sd.InputStream(
                samplerate=fs,
                channels=1,
                dtype="float32",
                blocksize=block_samples,
                device=self.device,
            ) as stream:
                for _ in range(max_blocks):
                    if cancel_check and cancel_check():
                        return ""
                    data, _ = stream.read(block_samples)
                    mono = np.squeeze(data).copy()
                    if on_audio_frame is not None:
                        try:
                            on_audio_frame(mono, fs)
                        except Exception:
                            pass
                    is_speech, vad_state = self._is_speech_frame(mono, vad_state)

                    if is_speech:
                        consecutive_speech += 1
                        if not speech_started and consecutive_speech >= 3:
                            speech_started = True
                            chunks.extend(list(pre_roll))
                        if speech_started:
                            chunks.append(mono)
                        else:
                            pre_roll.append(mono)
                        silent_blocks = 0
                    elif speech_started:
                        chunks.append(mono)
                        silent_blocks += 1

                        # Streaming partial only after >= 1.0s of speech to avoid extra Whisper contention
                        now = time.monotonic()
                        if on_partial and (now - last_partial_time) >= 1.0 and len(chunks) >= 30:
                            last_partial_time = now
                            partial_audio = np.concatenate(chunks).astype(np.float32)
                            partial = self._transcribe_audio(partial_audio)
                            if partial and partial != last_partial_text:
                                last_partial_text = partial
                                try:
                                    on_partial(partial)
                                except Exception:
                                    pass
                                if _UNFINISHED_TAIL_RE.search(partial):
                                    max_silent_blocks = base_silent_blocks + grace_blocks
                                else:
                                    max_silent_blocks = base_silent_blocks

                        if silent_blocks >= max_silent_blocks:
                            break
                    else:
                        consecutive_speech = 0
                        pre_roll.append(mono)
        except Exception as e:
            print(f"Microphone error in STT.listen: {e}")
            return ""
        finally:
            MIC_OWNERSHIP.release("stt_listen")

        if not chunks or not speech_started:
            return ""

        audio = np.concatenate(chunks).astype(np.float32)
        text = self._transcribe_audio(audio)
        if not text:
            return ""

        if self._carry_text:
            text = f"{self._carry_text} {text}".strip()
            self._carry_text = ""

        print(f"DEBUG STT: {text}")
        return text

    def watch_barge_in(
        self,
        stop_event: threading.Event,
        on_barge_in: Callable[[], None],
        consecutive_frames: int = 6,
    ) -> threading.Thread:
        """
        Monitor the microphone while Luna is speaking. If sustained user speech
        is detected (>= consecutive_frames of 32ms), invoke on_barge_in() once
        and exit.
        """
        def _monitor():
            fs = 16000
            block_samples = 512
            hits = 0
            vad_state = None
            if not MIC_OWNERSHIP.acquire("barge_in", timeout=1.5):
                return
            try:
                with sd.InputStream(
                    samplerate=fs,
                    channels=1,
                    dtype="float32",
                    blocksize=block_samples,
                    device=self.device,
                ) as stream:
                    while not stop_event.is_set():
                        data, _ = stream.read(block_samples)
                        if stop_event.is_set():
                            break
                        mono = np.squeeze(data).copy()
                        # Higher threshold during playback to reject laptop speaker bleed
                        rms = float(np.sqrt(np.mean(mono ** 2)))
                        if rms < max(self.energy_threshold * 3.5, 0.065):
                            hits = 0
                            continue
                        is_speech, vad_state = self._is_speech_frame(mono, vad_state)
                        if is_speech:
                            hits += 1
                            if hits >= consecutive_frames:
                                try:
                                    on_barge_in()
                                finally:
                                    return
                        else:
                            hits = 0
            except Exception as e:
                print(f"Barge-in monitor stopped: {e}")
            finally:
                MIC_OWNERSHIP.release("barge_in")

        t = threading.Thread(target=_monitor, daemon=True)
        t.start()
        return t
