import threading
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel


class WakeWordListener:
    """
    Listens in short chunks for the 'Luna' wake word using faster-whisper.
    Supports clean cancellation via stop().
    """

    def __init__(self, device=None, start_paused: bool = False):
        import torch
        hw_device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if hw_device == "cuda" else "int8"
        self.model = WhisperModel("base", device=hw_device, compute_type=compute_type)
        self.device = device
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        if start_paused:
            self._pause_event.set()

    def stop(self):
        self._stop_event.set()

    def pause(self):
        self._pause_event.set()

    def resume(self):
        self._pause_event.clear()

    def reset(self):
        self._stop_event.clear()
        self._pause_event.clear()

    def listen_for_wake(self) -> bool:
        print("Listening for 'Luna'...")
        fs = 16000
        duration = 1.5

        while not self._stop_event.is_set():
            if self._pause_event.is_set():
                self._stop_event.wait(0.2)
                continue

            audio = sd.rec(
                int(duration * fs),
                samplerate=fs,
                channels=1,
                dtype="int16",
                device=self.device,
            )
            sd.wait()

            if self._stop_event.is_set() or self._pause_event.is_set():
                continue

            audio_f32 = np.squeeze(audio).astype(np.float32) / 32768.0
            segments, _ = self.model.transcribe(audio_f32, beam_size=1)

            for segment in segments:
                text = segment.text.lower().strip()
                if text:
                    print(f"HEARD: {text}")
                if "luna" in text:
                    print("Wake word detected!")
                    return True

        return False
