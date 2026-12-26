from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
import logging
from pathlib import Path
import tempfile
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
try:
    import onnxruntime as ort
except Exception:
    ort = None

from audio.audio_capture import (
    FRAME_SAMPLES_80MS,
    MIC_OWNERSHIP,
    TARGET_SAMPLE_RATE,
    AudioOwnershipManager,
    CircularAudioBuffer,
    ContinuousAudioCapture,
)
from audio.wake_word_config import (
    WakeWordAliasConfig,
    WakeWordConfig,
    check_sherpa_phrase_support,
    load_wake_word_config,
    resolve_sherpa_model_dir,
)


logger = logging.getLogger("luna.wake_word")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)


class WakeWordState(str, Enum):
    INITIALIZING = "INITIALIZING"
    IDLE_LISTENING = "IDLE_LISTENING"
    POTENTIAL_WAKE_DETECTED = "POTENTIAL_WAKE_DETECTED"
    VERIFYING_WAKE_WORD = "VERIFYING_WAKE_WORD"
    VOICE_SESSION_ACTIVE = "VOICE_SESSION_ACTIVE"
    RESPONSE_PLAYBACK = "RESPONSE_PLAYBACK"
    COOLDOWN = "COOLDOWN"
    ERROR = "ERROR"


@dataclass
class WakeDetectionEvent:
    alias: str
    confidence: float
    verified: bool
    audio_buffer: np.ndarray
    sample_rate: int = TARGET_SAMPLE_RATE
    timestamp: float = 0.0


class _SileroSpeechGate:
    """
    Lightweight Silero VAD + RMS energy gate.
    Used ONLY for speech activity gating (idle CPU optimization and Stage 2
    speech-continuity verification). Never authorizes wake-word activation alone.
    """

    def __init__(self, energy_floor: float = 0.005, prob_threshold: float = 0.35):
        self.energy_floor = float(energy_floor)
        self.prob_threshold = float(prob_threshold)
        self._vad = None
        self._lock = threading.Lock()

    def _get_vad(self):
        if self._vad is not None:
            return self._vad if self._vad is not False else None
        with self._lock:
            if self._vad is None:
                try:
                    from faster_whisper.vad import get_vad_model
                    self._vad = get_vad_model()
                except Exception as exc:
                    logger.warning("Silero VAD unavailable (%s); using RMS gate only.", exc)
                    self._vad = False
        return self._vad if self._vad is not False else None

    def frame_speech_probability(self, frame_f32: np.ndarray) -> Tuple[bool, float]:
        if frame_f32 is None or len(frame_f32) == 0:
            return False, 0.0
        rms = float(np.sqrt(np.mean(frame_f32 ** 2)))
        if rms < self.energy_floor:
            return False, 0.0

        vad = self._get_vad()
        if vad is None:
            return True, min(1.0, rms / max(self.energy_floor * 4.0, 1e-6))

        max_prob = 0.0
        try:
            for start in range(0, len(frame_f32) - 511, 512):
                chunk = frame_f32[start : start + 512].astype(np.float32)
                if hasattr(vad, "audio_probability"):
                    p = float(vad.audio_probability(chunk))
                else:
                    p = float(np.max(vad(chunk[None, :])))
                if p > max_prob:
                    max_prob = p
        except Exception:
            return True, min(1.0, rms / max(self.energy_floor * 4.0, 1e-6))

        return max_prob >= self.prob_threshold, max_prob

    def window_speech_ratio(self, audio_f32: np.ndarray) -> float:
        if audio_f32 is None or len(audio_f32) < 512:
            return 0.0
        speech_chunks = 0
        total_chunks = 0
        for start in range(0, len(audio_f32) - 511, 512):
            total_chunks += 1
            is_sp, _ = self.frame_speech_probability(audio_f32[start : start + 512])
            if is_sp:
                speech_chunks += 1
        return speech_chunks / max(1, total_chunks)


class SherpaOnnxKWS:
    """
    Primary open-vocabulary Keyword Spotting engine using sherpa-onnx
    (kws-zipformer-gigaspeech-3.3M int8) with BPE keyword configuration.
    Supports configurable English phrases offline without custom training.
    """

    def __init__(self, model_dir: str = "models/sherpa_kws", num_threads: int = 1):
        self.model_dir = model_dir
        self.num_threads = int(num_threads)
        self._kws = None
        self._stream = None
        self._tag_to_phrase: Dict[str, str] = {}
        self._lock = threading.Lock()
        self._kw_file: Optional[Path] = None

    def initialize(self, aliases: List[WakeWordAliasConfig]) -> List[WakeWordAliasConfig]:
        import sherpa_onnx

        mdir = resolve_sherpa_model_dir(self.model_dir)
        if mdir is None:
            raise FileNotFoundError(
                f"sherpa-onnx KWS model directory not found: {self.model_dir}"
            )

        encoder = next(mdir.glob("encoder-*.int8.onnx"), None) or next(mdir.glob("encoder-*.onnx"), None)
        decoder = next(mdir.glob("decoder-*.int8.onnx"), None) or next(mdir.glob("decoder-*.onnx"), None)
        joiner = next(mdir.glob("joiner-*.int8.onnx"), None) or next(mdir.glob("joiner-*.onnx"), None)
        tokens = mdir / "tokens.txt"
        if not (encoder and decoder and joiner and tokens.exists()):
            raise FileNotFoundError(f"Incomplete sherpa-onnx KWS model files in {mdir}")

        active: List[WakeWordAliasConfig] = []
        kw_lines: List[str] = []
        tag_map: Dict[str, str] = {}

        for alias in aliases:
            if not alias.enabled:
                continue
            ok, bpe_tokens, _ = check_sherpa_phrase_support(alias.phrase, self.model_dir)
            if not ok:
                continue
            tag = alias.phrase.replace(" ", "_")
            boost = float(getattr(alias, "boost", 1.2 if alias.is_single_word() else 1.8))
            thresh = float(alias.sensitivity)
            kw_lines.append(f"{bpe_tokens} :{boost:.2f} #{thresh:.2f} @{tag}")
            tag_map[tag.lower()] = alias.phrase
            active.append(alias)

        with self._lock:
            self._tag_to_phrase = tag_map
            if not kw_lines:
                self._kws = None
                self._stream = None
                return []

            if self._kw_file is None:
                fd, tmp_name = tempfile.mkstemp(prefix="luna_kws_", suffix=".txt")
                os_close = getattr(__import__("os"), "close")
                os_close(fd)
                self._kw_file = Path(tmp_name)
            self._kw_file.write_text("\n".join(kw_lines) + "\n", encoding="utf-8")

            self._kws = sherpa_onnx.KeywordSpotter(
                tokens=str(tokens),
                encoder=str(encoder),
                decoder=str(decoder),
                joiner=str(joiner),
                num_threads=self.num_threads,
                keywords_file=str(self._kw_file),
                provider="cpu",
            )
            self._stream = self._kws.create_stream()
            logger.info(
                "sherpa-onnx KWS initialized (%s) | active_aliases=%s",
                encoder.name,
                [a.phrase for a in active],
            )
        return active

    def reset_buffers(self) -> None:
        with self._lock:
            if self._kws is not None and self._stream is not None:
                self._kws.reset_stream(self._stream)

    def score_frame(
        self,
        frame_f32: np.ndarray,
        active_aliases: List[WakeWordAliasConfig],
    ) -> Dict[str, float]:
        if not active_aliases:
            return {}
        with self._lock:
            if self._kws is None or self._stream is None:
                return {}
            self._stream.accept_waveform(TARGET_SAMPLE_RATE, np.asarray(frame_f32, dtype=np.float32))
            while self._kws.is_ready(self._stream):
                self._kws.decode_stream(self._stream)
                res = self._kws.get_result(self._stream)
                if res:
                    self._kws.reset_stream(self._stream)
                    phrase = self._tag_to_phrase.get(res.strip().lower(), res.replace("_", " "))
                    return {phrase: 1.0}
        return {}

    def test_audio_clip(self, phrase: str, audio_f32: np.ndarray, sensitivity: float = 0.25) -> bool:
        """Offline test helper for a single phrase against a recorded clip."""
        temp_alias = WakeWordAliasConfig(phrase=phrase, enabled=True, sensitivity=sensitivity)
        temp_kws = SherpaOnnxKWS(model_dir=self.model_dir, num_threads=1)
        active = temp_kws.initialize([temp_alias])
        if not active:
            return False
        padded = np.concatenate([
            np.asarray(audio_f32, dtype=np.float32).reshape(-1),
            np.zeros(int(0.4 * TARGET_SAMPLE_RATE), dtype=np.float32),
        ])
        for pos in range(0, len(padded), FRAME_SAMPLES_80MS):
            chunk = padded[pos : pos + FRAME_SAMPLES_80MS]
            if len(chunk) < FRAME_SAMPLES_80MS:
                chunk = np.pad(chunk, (0, FRAME_SAMPLES_80MS - len(chunk)))
            scores = temp_kws.score_frame(chunk, active)
            if scores:
                return True
        return False


class SharedBackboneKWS:
    """
    Optional secondary engine: openWakeWord ONNX feature extractor
    driving custom trained & validated .onnx classifier heads.
    """

    def __init__(self, ncpu: int = 1):
        self._ncpu = int(ncpu)
        self._features = None
        self._sessions: Dict[str, ort.InferenceSession] = {}
        self._session_labels: Dict[str, List[str]] = {}
        self._lock = threading.Lock()
        self._initialized = False

    def initialize(self, aliases: List[WakeWordAliasConfig]) -> List[WakeWordAliasConfig]:
        if ort is None:
            logger.warning("onnxruntime unavailable; openWakeWord backend disabled.")
            return []
        with self._lock:
            if not self._initialized:
                from openwakeword.utils import AudioFeatures

                self._features = AudioFeatures(
                    ncpu=self._ncpu,
                    inference_framework="onnx",
                    device="cpu",
                )
                self._initialized = True

            self._sessions.clear()
            self._session_labels.clear()
            active: List[WakeWordAliasConfig] = []

            opts = ort.SessionOptions()
            opts.inter_op_num_threads = self._ncpu
            opts.intra_op_num_threads = self._ncpu

            for alias in aliases:
                if not alias.enabled or not alias.is_ready(engine="openwakeword"):
                    continue
                mpath = alias.resolved_model_path()
                if mpath is None:
                    continue
                key = str(mpath.resolve())
                if key not in self._sessions:
                    sess = ort.InferenceSession(key, sess_options=opts, providers=["CPUExecutionProvider"])
                    self._sessions[key] = sess
                    self._session_labels[key] = self._load_manifest_labels(mpath)
                active.append(alias)
            return active

    @staticmethod
    def _load_manifest_labels(model_path: Path) -> List[str]:
        manifest = model_path.with_suffix(".json")
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                labels = data.get("classes") or data.get("labels") or []
                if isinstance(labels, list):
                    return [str(x).lower() for x in labels]
            except Exception:
                pass
        return []

    def reset_buffers(self) -> None:
        with self._lock:
            if self._features is not None:
                try:
                    self._features.reset()
                except Exception:
                    pass

    def score_frame(
        self,
        frame_f32: np.ndarray,
        active_aliases: List[WakeWordAliasConfig],
    ) -> Dict[str, float]:
        if not active_aliases or self._features is None:
            return {}

        pcm_i16 = np.clip(frame_f32 * 32767.0, -32768.0, 32767.0).astype(np.int16)
        with self._lock:
            self._features(pcm_i16)
            emb = self._features.get_features(16)

            raw_outputs: Dict[str, np.ndarray] = {}
            for key, sess in self._sessions.items():
                in_name = sess.get_inputs()[0].name
                x = emb.astype(np.float32)
                if len(sess.get_inputs()[0].shape) == 2:
                    x = x.reshape(1, -1)
                out = sess.run(None, {in_name: x})[0]
                raw_outputs[key] = np.asarray(out, dtype=np.float32).reshape(-1)

        scores: Dict[str, float] = {}
        for alias in active_aliases:
            mpath = alias.resolved_model_path()
            if mpath is None:
                continue
            probs = raw_outputs.get(str(mpath.resolve()))
            if probs is None or len(probs) == 0:
                continue
            if len(probs) == 1:
                scores[alias.phrase] = float(probs[0])
            else:
                labels = self._session_labels.get(str(mpath.resolve()), [])
                target_cls = (alias.model_class or alias.slug()).lower()
                if target_cls in labels:
                    scores[alias.phrase] = float(probs[labels.index(target_cls)])
                elif alias.phrase.lower() in labels:
                    scores[alias.phrase] = float(probs[labels.index(alias.phrase.lower())])
        return scores


class WakeWordEngine:
    """
    Always-on, local, two-stage multi-alias wake-word detection engine with
    explicit 8-state machine, WASAPI audio capture, circular pre-roll buffer,
    and exclusive microphone ownership coordination.
    """

    def __init__(
        self,
        config: Optional[WakeWordConfig] = None,
        ownership: Optional[AudioOwnershipManager] = None,
        on_state_change: Optional[Callable[[WakeWordState, WakeWordState, str], None]] = None,
        start_paused: bool = False,
    ):
        self.config = config or load_wake_word_config()
        self.ownership = ownership or MIC_OWNERSHIP
        self._on_state_change = on_state_change

        self._state = WakeWordState.INITIALIZING
        self._state_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        if start_paused:
            self._pause_event.set()

        self.ring_buffer = CircularAudioBuffer(
            max_seconds=max(2.5, self.config.pre_roll_sec + self.config.post_wake_tail_sec + 1.0),
            sample_rate=TARGET_SAMPLE_RATE,
        )
        self.capture = ContinuousAudioCapture(
            device=self.config.mic_device,
            frame_samples=FRAME_SAMPLES_80MS,
        )
        self.kws = self._create_kws_backend()
        self.vad_gate = _SileroSpeechGate(
            energy_floor=self.config.vad_energy_floor,
            prob_threshold=self.config.vad_prob_threshold,
        )
        self._active_aliases: List[WakeWordAliasConfig] = []
        self._cooldown_until: float = 0.0
        self._last_error: str = ""

    def _create_kws_backend(self):
        if self.config.engine == "openwakeword":
            return SharedBackboneKWS(ncpu=1)
        return SherpaOnnxKWS(model_dir=self.config.sherpa_model_dir, num_threads=1)

    @property
    def state(self) -> WakeWordState:
        with self._state_lock:
            return self._state

    @property
    def active_aliases(self) -> List[WakeWordAliasConfig]:
        return list(self._active_aliases)

    def _set_state(self, new_state: WakeWordState, reason: str = "") -> None:
        with self._state_lock:
            old = self._state
            if old == new_state:
                return
            self._state = new_state
        logger.info("State %s -> %s%s", old.value, new_state.value, f" ({reason})" if reason else "")
        if self._on_state_change is not None:
            try:
                self._on_state_change(old, new_state, reason)
            except Exception:
                pass

    def initialize(self) -> None:
        self._set_state(WakeWordState.INITIALIZING, f"engine={self.config.engine}")
        self.config.ensure_default_aliases()
        try:
            self._active_aliases = self.kws.initialize(self.config.aliases)
        except Exception as exc:
            self._last_error = str(exc)
            self._active_aliases = []
            self._set_state(WakeWordState.ERROR, f"KWS init failed: {exc}")
            logger.error("WakeWordEngine initialization failed: %s", exc)
            return

        ready_names = [a.phrase for a in self._active_aliases]
        logger.info(
            "WakeWordEngine initialized | engine=%s | mic_device=%s | active_aliases=%s",
            self.config.engine,
            self.config.mic_device if self.config.mic_device is not None else "System Default (WASAPI)",
            ready_names,
        )

    def reload_config(self, new_config: WakeWordConfig) -> None:
        engine_changed = (new_config.engine != self.config.engine)
        self.config = new_config
        self.capture.device = new_config.mic_device
        self.vad_gate.energy_floor = new_config.vad_energy_floor
        self.vad_gate.prob_threshold = new_config.vad_prob_threshold
        if engine_changed:
            self.kws = self._create_kws_backend()
        try:
            self._active_aliases = self.kws.initialize(new_config.aliases)
        except Exception as exc:
            self._last_error = str(exc)
            self._active_aliases = []
            self._set_state(WakeWordState.ERROR, f"reload failed: {exc}")

    def pause(self) -> None:
        self._pause_event.set()
        self.capture.stop()
        self.ownership.release("idle_wake")

    def resume(self) -> None:
        self._pause_event.clear()

    def stop(self) -> None:
        self._stop_event.set()
        self.capture.stop()
        self.ownership.release("idle_wake")

    def reset(self) -> None:
        self._stop_event.clear()
        self._pause_event.clear()

    def notify_response_playback(self) -> None:
        self._set_state(WakeWordState.RESPONSE_PLAYBACK, "TTS playback")

    def notify_voice_session_ended(self) -> None:
        self._cooldown_until = time.monotonic() + max(0.0, float(self.config.cooldown_sec))
        self.kws.reset_buffers()
        self.ring_buffer.clear()
        self._set_state(WakeWordState.COOLDOWN, f"cooldown {self.config.cooldown_sec:.1f}s")

    def _verify_candidate(
        self,
        candidate_alias: str,
        peak_score: float,
        frame_scores: List[float],
    ) -> Tuple[bool, float]:
        self._set_state(WakeWordState.VERIFYING_WAKE_WORD, f"alias={candidate_alias}")
        if not self.config.verification_enabled:
            return True, peak_score

        window = self.ring_buffer.get_recent(self.config.pre_roll_sec)
        speech_ratio = self.vad_gate.window_speech_ratio(window)
        if speech_ratio < 0.08:
            logger.info(
                "Stage 2 rejected '%s': insufficient speech activity (ratio=%.2f)",
                candidate_alias,
                speech_ratio,
            )
            return False, peak_score

        # sherpa-onnx emits binary match confidence 1.0 on acoustic decoder hit
        if self.config.engine == "sherpa_onnx":
            logger.info("Stage 2 VERIFIED '%s' (speech_ratio=%.2f)", candidate_alias, speech_ratio)
            return True, peak_score

        avg_top = float(np.mean(sorted(frame_scores, reverse=True)[:2])) if frame_scores else peak_score
        verified_score = 0.65 * peak_score + 0.35 * avg_top
        passed = verified_score >= float(self.config.verification_threshold)
        return passed, verified_score

    def listen_for_wake(self) -> Optional[WakeDetectionEvent]:
        if not self._active_aliases and self.state == WakeWordState.INITIALIZING:
            self.initialize()

        backoff = 0.5
        consecutive_hits: Dict[str, int] = {}
        hit_scores: Dict[str, List[float]] = {}
        required_frames = 1 if self.config.engine == "sherpa_onnx" else max(
            1, int(round(self.config.min_detection_duration_ms / 80.0))
        )
        vad_hangover = 0

        while not self._stop_event.is_set():
            if self._pause_event.is_set() or not self.config.enabled:
                self.capture.stop()
                self.ownership.release("idle_wake")
                self._stop_event.wait(0.15)
                continue

            if self.ownership.is_yield_requested("idle_wake"):
                self.capture.stop()
                self.ownership.release("idle_wake")
                self._stop_event.wait(0.1)
                continue

            if time.monotonic() < self._cooldown_until:
                if self.state != WakeWordState.COOLDOWN:
                    self._set_state(WakeWordState.COOLDOWN, "waiting cooldown")
                self._stop_event.wait(0.08)
                continue

            if self.ownership.owner != "idle_wake":
                if not self.ownership.acquire("idle_wake", timeout=0.5):
                    continue

            if not self.capture.is_healthy():
                try:
                    self.capture.start()
                    backoff = 0.5
                    logger.info(
                        "Audio capture active | device=%s | native_sr=%d Hz",
                        self.capture.active_device,
                        self.capture.active_sample_rate,
                    )
                    self._set_state(WakeWordState.IDLE_LISTENING, "stream active")
                except Exception as exc:
                    self._last_error = str(exc)
                    self._set_state(WakeWordState.ERROR, f"mic open failed: {exc}")
                    self.capture.stop()
                    self.ownership.release("idle_wake")
                    self._stop_event.wait(backoff)
                    backoff = min(5.0, backoff * 2.0)
                    continue

            if self.state not in (
                WakeWordState.IDLE_LISTENING,
                WakeWordState.POTENTIAL_WAKE_DETECTED,
            ):
                self._set_state(WakeWordState.IDLE_LISTENING, "ready")

            frame = self.capture.read_frame(timeout=0.2)
            if frame is None:
                if not self.capture.is_healthy():
                    logger.warning("Microphone stream stalled/disconnected; recovering...")
                    self._set_state(WakeWordState.ERROR, "stream disconnected")
                    self.capture.stop()
                continue

            self.ring_buffer.append(frame)

            if not self._active_aliases:
                continue

            is_speech, _ = self.vad_gate.frame_speech_probability(frame)
            if is_speech:
                vad_hangover = 5  # ~400 ms hangover so trailing phonemes aren't clipped
            elif vad_hangover > 0:
                vad_hangover -= 1
            else:
                consecutive_hits.clear()
                hit_scores.clear()
                if self.state == WakeWordState.POTENTIAL_WAKE_DETECTED:
                    self._set_state(WakeWordState.IDLE_LISTENING, "speech ended")
                continue

            scores = self.kws.score_frame(frame, self._active_aliases)
            if not scores:
                continue

            best_alias = max(scores, key=scores.get)
            best_score = scores[best_alias]
            alias_cfg = self.config.get_alias(best_alias)
            thresh = 0.5 if self.config.engine == "sherpa_onnx" else (
                alias_cfg.sensitivity if alias_cfg else self.config.initial_threshold
            )

            if best_score >= thresh:
                consecutive_hits[best_alias] = consecutive_hits.get(best_alias, 0) + 1
                hit_scores.setdefault(best_alias, []).append(best_score)
                self._set_state(
                    WakeWordState.POTENTIAL_WAKE_DETECTED,
                    f"{best_alias}={best_score:.3f} ({consecutive_hits[best_alias]}/{required_frames})",
                )
                if consecutive_hits[best_alias] >= required_frames:
                    peak = max(hit_scores[best_alias])
                    passed, final_score = self._verify_candidate(
                        best_alias, peak, hit_scores[best_alias]
                    )
                    consecutive_hits.clear()
                    hit_scores.clear()
                    if passed:
                        tail_frames = max(0, int(round(self.config.post_wake_tail_sec / 0.08)))
                        for _ in range(tail_frames):
                            if self._stop_event.is_set() or self._pause_event.is_set():
                                break
                            tail = self.capture.read_frame(timeout=0.12)
                            if tail is not None:
                                self.ring_buffer.append(tail)

                        buffered = self.ring_buffer.get_recent(
                            self.config.pre_roll_sec + self.config.post_wake_tail_sec
                        )
                        self._set_state(WakeWordState.VOICE_SESSION_ACTIVE, f"alias={best_alias}")
                        self.capture.stop()
                        self.ownership.release("idle_wake")
                        self.kws.reset_buffers()
                        return WakeDetectionEvent(
                            alias=best_alias,
                            confidence=final_score,
                            verified=True,
                            audio_buffer=buffered,
                            sample_rate=TARGET_SAMPLE_RATE,
                            timestamp=time.time(),
                        )
                    else:
                        self._set_state(WakeWordState.IDLE_LISTENING, "verification rejected")


        self.capture.stop()
        self.ownership.release("idle_wake")
        return None


class WakeWordListener:
    """Backwards-compatible wrapper around WakeWordEngine for CLI and legacy callers."""

    def __init__(self, device=None, start_paused: bool = False):
        cfg = load_wake_word_config()
        if device is not None:
            cfg.mic_device = device
        self.engine = WakeWordEngine(config=cfg, start_paused=start_paused)

    def stop(self):
        self.engine.stop()

    def pause(self):
        self.engine.pause()

    def resume(self):
        self.engine.resume()

    def reset(self):
        self.engine.reset()

    def listen_for_wake(self) -> bool:
        evt = self.engine.listen_for_wake()
        return evt is not None
