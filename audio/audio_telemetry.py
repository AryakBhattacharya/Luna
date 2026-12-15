from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass
class AudioTelemetryFrame:
    rms: float = 0.0
    low: float = 0.0
    mid: float = 0.0
    high: float = 0.0


class AudioAnalyzer:
    """
    Thread-safe real-time audio analyzer computing smoothed RMS amplitude and
    Low (20-250 Hz), Mid (250-2000 Hz), and High (2000-8000 Hz) spectrum energy
    from live microphone or TTS playback PCM chunks.
    """

    def __init__(self, smoothing: float = 0.35):
        self._lock = threading.Lock()
        self._smoothing = max(0.05, min(0.95, float(smoothing)))
        self._frame = AudioTelemetryFrame()

    @staticmethod
    def analyze_chunk(pcm: np.ndarray, sample_rate: int = 16000) -> AudioTelemetryFrame:
        if pcm is None or len(pcm) == 0:
            return AudioTelemetryFrame()

        arr = np.asarray(pcm, dtype=np.float32)
        if arr.ndim > 1:
            arr = np.mean(arr, axis=1)

        rms = float(np.sqrt(np.mean(arr ** 2)))
        # Normalize RMS into perceptual 0..1 range
        rms_norm = min(1.0, rms * 4.5)

        n = len(arr)
        if n < 32 or sample_rate <= 0:
            return AudioTelemetryFrame(rms=rms_norm, low=rms_norm, mid=rms_norm * 0.7, high=rms_norm * 0.4)

        win = np.hanning(n).astype(np.float32)
        spec = np.abs(np.fft.rfft(arr * win)) / max(1.0, n / 2.0)
        freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))

        def _band(f_lo: float, f_hi: float, gain: float) -> float:
            mask = (freqs >= f_lo) & (freqs < f_hi)
            if not np.any(mask):
                return 0.0
            val = float(np.sqrt(np.mean(spec[mask] ** 2))) * gain
            return min(1.0, val)

        low = _band(20.0, 250.0, 6.0)
        mid = _band(250.0, 2000.0, 8.0)
        high = _band(2000.0, 8000.0, 11.0)
        return AudioTelemetryFrame(rms=rms_norm, low=low, mid=mid, high=high)

    def push_chunk(self, pcm: np.ndarray, sample_rate: int = 16000) -> AudioTelemetryFrame:
        raw = self.analyze_chunk(pcm, sample_rate=sample_rate)
        a = self._smoothing
        with self._lock:
            f = self._frame
            f.rms = (1.0 - a) * f.rms + a * raw.rms
            f.low = (1.0 - a) * f.low + a * raw.low
            f.mid = (1.0 - a) * f.mid + a * raw.mid
            f.high = (1.0 - a) * f.high + a * raw.high
            return AudioTelemetryFrame(f.rms, f.low, f.mid, f.high)

    def decay(self, factor: float = 0.82) -> AudioTelemetryFrame:
        with self._lock:
            f = self._frame
            f.rms *= factor
            f.low *= factor
            f.mid *= factor
            f.high *= factor
            return AudioTelemetryFrame(f.rms, f.low, f.mid, f.high)

    def reset(self) -> None:
        with self._lock:
            self._frame = AudioTelemetryFrame()

    def snapshot(self) -> AudioTelemetryFrame:
        with self._lock:
            f = self._frame
            return AudioTelemetryFrame(f.rms, f.low, f.mid, f.high)
