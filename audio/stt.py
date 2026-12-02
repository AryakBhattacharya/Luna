from collections import deque
import re
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel


class SpeechToText:
    """
    Fast CPU microphone STT using faster-whisper (int8) with energy-based VAD,
    pre-speech ring buffer, and hallucination filtering.
    """

    def __init__(self, model_size: str = "base", device=None):
        import torch
        hw_device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if hw_device == "cuda" else "int8"
        self.model = WhisperModel(model_size, device=hw_device, compute_type=compute_type)
        self.device = device

    @staticmethod
    def _is_hallucination(text: str) -> bool:
        if not text:
            return True
        ascii_chars = sum(1 for c in text if ord(c) < 128)
        if ascii_chars / max(1, len(text)) < 0.7:
            return True
        if re.search(r"(.{2,6})\1{4,}", text):
            return True
        return False

    def listen(
        self,
        duration: float = 12.0,
        silence_duration: float = 1.2,
        energy_threshold: float = 0.015,
    ) -> str:
        fs = 16000
        block_duration = 0.1
        block_samples = int(fs * block_duration)

        sd.stop()
        pre_roll = deque(maxlen=5)
        chunks = []
        speech_started = False
        consecutive_speech = 0
        silent_blocks = 0
        max_silent_blocks = int(silence_duration / block_duration)
        max_blocks = int(duration / block_duration)

        print("Listening...")
        with sd.InputStream(
            samplerate=fs,
            channels=1,
            dtype="float32",
            blocksize=block_samples,
            device=self.device,
        ) as stream:
            for _ in range(max_blocks):
                data, _ = stream.read(block_samples)
                mono = np.squeeze(data).copy()
                rms = float(np.sqrt(np.mean(mono ** 2)))

                if rms > energy_threshold:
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
                    if silent_blocks >= max_silent_blocks:
                        break
                else:
                    consecutive_speech = 0
                    pre_roll.append(mono)

        if not chunks or not speech_started:
            return ""

        audio = np.concatenate(chunks).astype(np.float32)
        segments, _ = self.model.transcribe(
            audio,
            language="en",
            beam_size=1,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            initial_prompt="Luna, weather, calendar, drive, gmail, tasks, volume, timer, open, search.",
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()

        if self._is_hallucination(text):
            print(f"DEBUG STT (filtered hallucination): {text}")
            return ""

        print(f"DEBUG STT: {text}")
        return text
