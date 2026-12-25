from __future__ import annotations

from contextlib import contextmanager
import math
import queue
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from scipy.signal import resample_poly
import sounddevice as sd


TARGET_SAMPLE_RATE = 16000
FRAME_SAMPLES_80MS = 1280  # 80 ms @ 16 kHz (openWakeWord standard frame)


class CircularAudioBuffer:
    """
    Lock-protected in-memory circular ring buffer for 16 kHz mono float32 audio.
    Never writes idle microphone audio to disk.
    """

    def __init__(self, max_seconds: float = 4.0, sample_rate: int = TARGET_SAMPLE_RATE):
        self.sample_rate = int(sample_rate)
        self.capacity = max(1, int(round(float(max_seconds) * self.sample_rate)))
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._write_pos = 0
        self._filled = 0
        self._lock = threading.Lock()

    def append(self, samples: np.ndarray) -> None:
        if samples is None or len(samples) == 0:
            return
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        n = len(arr)
        with self._lock:
            if n >= self.capacity:
                self._buf[:] = arr[-self.capacity :]
                self._write_pos = 0
                self._filled = self.capacity
                return

            end = self._write_pos + n
            if end <= self.capacity:
                self._buf[self._write_pos : end] = arr
            else:
                first = self.capacity - self._write_pos
                self._buf[self._write_pos :] = arr[:first]
                self._buf[: n - first] = arr[first:]

            self._write_pos = end % self.capacity
            self._filled = min(self.capacity, self._filled + n)

    def get_recent(self, seconds: Optional[float] = None) -> np.ndarray:
        with self._lock:
            if self._filled == 0:
                return np.empty(0, dtype=np.float32)
            count = self._filled if seconds is None else min(
                self._filled, max(0, int(round(float(seconds) * self.sample_rate)))
            )
            if count == 0:
                return np.empty(0, dtype=np.float32)

            start = (self._write_pos - count) % self.capacity
            if start < self._write_pos:
                return self._buf[start : self._write_pos].copy()
            return np.concatenate((self._buf[start:], self._buf[: self._write_pos])).copy()

    def clear(self) -> None:
        with self._lock:
            self._write_pos = 0
            self._filled = 0


class AudioOwnershipManager:
    """
    Coordinates exclusive microphone ownership between WakeWordEngine (idle),
    SpeechToText.listen() (active voice), and watch_barge_in() (playback).
    Prevents competing sounddevice input streams and deadlocks.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._owner: Optional[str] = None
        self._yield_requested_by: Optional[str] = None

    @property
    def owner(self) -> Optional[str]:
        with self._cond:
            return self._owner

    def is_yield_requested(self, current_owner: str) -> bool:
        with self._cond:
            return (
                self._owner == current_owner
                and self._yield_requested_by is not None
                and self._yield_requested_by != current_owner
            )

    def acquire(self, owner: str, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + max(0.05, float(timeout))
        with self._cond:
            if self._owner is not None and self._owner != owner:
                self._yield_requested_by = owner
                self._cond.notify_all()
            while self._owner is not None and self._owner != owner:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._yield_requested_by == owner:
                        self._yield_requested_by = None
                    return False
                self._cond.wait(timeout=remaining)
            self._owner = owner
            if self._yield_requested_by == owner:
                self._yield_requested_by = None
            return True

    def release(self, owner: str) -> None:
        with self._cond:
            if self._owner == owner:
                self._owner = None
                self._cond.notify_all()

    @contextmanager
    def hold(self, owner: str, timeout: float = 3.0):
        acquired = self.acquire(owner, timeout=timeout)
        try:
            yield acquired
        finally:
            if acquired:
                self.release(owner)


# Shared process-wide microphone ownership coordinator
MIC_OWNERSHIP = AudioOwnershipManager()


def get_wasapi_hostapi_index() -> Optional[int]:
    try:
        for idx, api in enumerate(sd.query_hostapis()):
            if "wasapi" in str(api.get("name", "")).lower():
                return idx
    except Exception:
        pass
    return None


def list_input_devices(prefer_wasapi: bool = True) -> List[Dict]:
    """Return available input devices, optionally prioritizing Windows WASAPI."""
    try:
        hostapis = sd.query_hostapis()
        devices = sd.query_devices()
    except Exception:
        return []

    wasapi_idx = get_wasapi_hostapi_index() if prefer_wasapi else None
    result: List[Dict] = []
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        api_idx = int(dev.get("hostapi", -1))
        api_name = hostapis[api_idx]["name"] if 0 <= api_idx < len(hostapis) else ""
        result.append(
            {
                "index": idx,
                "name": str(dev.get("name", f"Device {idx}")),
                "hostapi": api_name,
                "is_wasapi": (wasapi_idx is not None and api_idx == wasapi_idx),
                "default_samplerate": int(round(float(dev.get("default_samplerate", TARGET_SAMPLE_RATE)))),
                "max_input_channels": int(dev.get("max_input_channels", 1)),
            }
        )
    return result


def resolve_input_device(device: Optional[int]) -> Tuple[Optional[int], int, int]:
    """
    Resolve `(device_index, capture_samplerate, capture_channels)`.
    Prefers Windows WASAPI shared-mode default input when `device is None`,
    and falls back cleanly if 16 kHz is not natively supported.
    """
    selected_idx = device
    if selected_idx is None:
        wasapi_idx = get_wasapi_hostapi_index()
        if wasapi_idx is not None:
            try:
                api_info = sd.query_hostapis(wasapi_idx)
                def_in = api_info.get("default_input_device", -1)
                if def_in is not None and int(def_in) >= 0:
                    selected_idx = int(def_in)
            except Exception:
                pass
        if selected_idx is None:
            try:
                def_dev = sd.default.device
                if isinstance(def_dev, (list, tuple)) and len(def_dev) >= 1 and def_dev[0] is not None:
                    if int(def_dev[0]) >= 0:
                        selected_idx = int(def_dev[0])
            except Exception:
                pass

    # Determine native sample rate and channel count
    native_sr = TARGET_SAMPLE_RATE
    max_ch = 1
    try:
        info = sd.query_devices(selected_idx, kind="input")
        native_sr = int(round(float(info.get("default_samplerate", TARGET_SAMPLE_RATE)))) or TARGET_SAMPLE_RATE
        max_ch = max(1, int(info.get("max_input_channels", 1)))
    except Exception:
        pass

    # Prefer 16 kHz mono directly if supported by the driver (avoids resampling)
    channel_candidates = [1]
    if max_ch >= 2:
        channel_candidates.append(2)
    if max_ch > 2:
        channel_candidates.append(max_ch)

    for ch in channel_candidates:
        for sr in (TARGET_SAMPLE_RATE, native_sr, 48000, 44100):
            try:
                sd.check_input_settings(device=selected_idx, channels=ch, samplerate=sr, dtype="float32")
                return selected_idx, int(sr), int(ch)
            except Exception:
                continue

    return selected_idx, native_sr, min(max_ch, 2) if max_ch >= 2 else 1


def resample_to_16k_mono(audio: np.ndarray, src_rate: int) -> np.ndarray:
    """Convert mono/multi-channel float32 audio to 16 kHz mono float32."""
    if audio is None or len(audio) == 0:
        return np.empty(0, dtype=np.float32)
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = np.mean(arr, axis=1)
    if src_rate == TARGET_SAMPLE_RATE or src_rate <= 0:
        return arr.reshape(-1)
    g = math.gcd(TARGET_SAMPLE_RATE, int(src_rate))
    up = TARGET_SAMPLE_RATE // g
    down = int(src_rate) // g
    return resample_poly(arr, up, down).astype(np.float32)


class ContinuousAudioCapture:
    """
    Non-blocking continuous microphone capture pipeline producing fixed-size
    80 ms (1280-sample) 16 kHz mono float32 frames, with automatic WASAPI
    selection, native sample-rate conversion, and device disconnect recovery.
    """

    def __init__(
        self,
        device: Optional[int] = None,
        frame_samples: int = FRAME_SAMPLES_80MS,
        max_queue_frames: int = 64,
        on_status: Optional[Callable[[str], None]] = None,
    ):
        self.device = device
        self.frame_samples = int(frame_samples)
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=max_queue_frames)
        self._stream: Optional[sd.InputStream] = None
        self._lock = threading.RLock()
        self._running = False
        self._native_sr = TARGET_SAMPLE_RATE
        self._channels = 1
        self._resolved_device: Optional[int] = None
        self._residual = np.empty(0, dtype=np.float32)
        self._last_callback_time = 0.0
        self._on_status = on_status

    @property
    def active_sample_rate(self) -> int:
        return self._native_sr

    @property
    def active_device(self) -> Optional[int]:
        return self._resolved_device

    def _emit_status(self, msg: str) -> None:
        if self._on_status is not None:
            try:
                self._on_status(msg)
            except Exception:
                pass

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        self._last_callback_time = time.monotonic()
        if indata is None or len(indata) == 0:
            return
        mono = indata[:, 0] if indata.ndim > 1 and indata.shape[1] == 1 else (
            np.mean(indata, axis=1) if indata.ndim > 1 else indata
        )
        chunk = resample_to_16k_mono(mono, self._native_sr)
        if len(chunk) == 0:
            return
        if len(self._residual) > 0:
            chunk = np.concatenate((self._residual, chunk))

        pos = 0
        total = len(chunk)
        while pos + self.frame_samples <= total:
            frame = chunk[pos : pos + self.frame_samples].copy()
            pos += self.frame_samples
            try:
                self._queue.put_nowait(frame)
            except queue.Full:
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(frame)
                except queue.Full:
                    pass
        self._residual = chunk[pos:].copy()

    def start(self) -> bool:
        with self._lock:
            if self._stream is not None and self._stream.active:
                return True
            self.stop()
            dev_idx, sr, ch = resolve_input_device(self.device)
            candidates = [(dev_idx, sr, ch)]
            try:
                info = sd.query_devices(dev_idx, kind="input")
                max_ch = max(1, int(info.get("max_input_channels", 1)))
                nat_sr = int(round(float(info.get("default_samplerate", sr)))) or sr
                for alt_ch in (max_ch, 2, 1):
                    for alt_sr in (nat_sr, 48000, 44100, TARGET_SAMPLE_RATE):
                        cand = (dev_idx, alt_sr, alt_ch)
                        if cand not in candidates:
                            candidates.append(cand)
            except Exception:
                pass
            if self.device is None:
                try:
                    def_in = sd.default.device[0]
                    if def_in is not None and int(def_in) >= 0:
                        d_info = sd.query_devices(int(def_in), kind="input")
                        candidates.append((int(def_in), int(round(float(d_info.get("default_samplerate", 16000)))), 1))
                except Exception:
                    pass

            last_exc = None
            for c_dev, c_sr, c_ch in candidates:
                try:
                    self._resolved_device = c_dev
                    self._native_sr = c_sr
                    self._channels = c_ch
                    self._residual = np.empty(0, dtype=np.float32)
                    blocksize = max(256, int(round(c_sr * (self.frame_samples / TARGET_SAMPLE_RATE))))
                    stream = sd.InputStream(
                        samplerate=c_sr,
                        channels=c_ch,
                        dtype="float32",
                        blocksize=blocksize,
                        device=c_dev,
                        callback=self._callback,
                    )
                    stream.start()
                    self._stream = stream
                    self._running = True
                    self._last_callback_time = time.monotonic()
                    return True
                except Exception as exc:
                    last_exc = exc
            raise last_exc or RuntimeError("Unable to open audio input stream.")

    def stop(self) -> None:
        with self._lock:
            self._running = False
            if self._stream is not None:
                try:
                    self._stream.stop()
                except Exception:
                    pass
                try:
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._residual = np.empty(0, dtype=np.float32)
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break

    def is_healthy(self, stall_timeout: float = 2.5) -> bool:
        with self._lock:
            if not self._running or self._stream is None:
                return False
            try:
                if not self._stream.active:
                    return False
            except Exception:
                return False
        if self._last_callback_time > 0 and (time.monotonic() - self._last_callback_time) > stall_timeout:
            return False
        return True

    def read_frame(self, timeout: float = 0.25) -> Optional[np.ndarray]:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
