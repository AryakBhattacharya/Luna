from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from audio.audio_capture import (
    AudioOwnershipManager,
    CircularAudioBuffer,
    resample_to_16k_mono,
)
from audio.wake_word import (
    SherpaOnnxKWS,
    WakeWordEngine,
    WakeWordState,
)
from audio.wake_word_config import (
    ADDITIONAL_ALIASES,
    PRIMARY_ALIASES,
    STATUS_MODEL_REQUIRED,
    STATUS_READY,
    STATUS_UNSUPPORTED,
    WakeWordConfig,
    check_sherpa_phrase_support,
    load_wake_word_config,
    save_wake_word_config,
)


class TestWakeWordConfigAndCapture(unittest.TestCase):
    def test_default_aliases_and_sherpa_vocabulary_support(self):
        cfg = WakeWordConfig()
        cfg.ensure_default_aliases()

        # Primary phrase is Hey Luna
        self.assertEqual(cfg.primary_phrase, "Hey Luna")
        self.assertEqual(cfg.engine, "sherpa_onnx")

        # 2-word primary aliases enabled by default; 1-word primary aliases disabled by default
        for p in ("Hey Luna", "Hey Babe", "Hey Bro"):
            a = cfg.get_alias(p)
            self.assertIsNotNone(a)
            self.assertTrue(a.enabled)
            self.assertEqual(a.status_label(cfg.engine, cfg.sherpa_model_dir), STATUS_READY)

        for p in ("Luna", "Babe", "Bro"):
            a = cfg.get_alias(p)
            self.assertIsNotNone(a)
            self.assertFalse(a.enabled)
            self.assertEqual(a.status_label(cfg.engine, cfg.sherpa_model_dir), STATUS_READY)

        # All 9 additional aliases present & configurable
        for p in ADDITIONAL_ALIASES:
            a = cfg.get_alias(p)
            self.assertIsNotNone(a)
            self.assertFalse(a.enabled)
            ok, _, st = check_sherpa_phrase_support(p, cfg.sherpa_model_dir)
            self.assertTrue(ok)
            self.assertEqual(st, STATUS_READY)

        # Non-ASCII / unsupported phrase check
        ok_bad, _, st_bad = check_sherpa_phrase_support("こんにちは", cfg.sherpa_model_dir)
        self.assertFalse(ok_bad)
        self.assertEqual(st_bad, STATUS_UNSUPPORTED)

    def test_config_persistence_and_openwakeword_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "wake_word_config.json"
            cfg = WakeWordConfig(engine="openwakeword")
            cfg.ensure_default_aliases()
            self.assertEqual(cfg.get_alias("Hey Luna").status_label("openwakeword"), STATUS_MODEL_REQUIRED)
            self.assertEqual(cfg.get_activatable_aliases(), [])

            ok, _ = cfg.add_alias("Hey Computer", enabled=True)
            self.assertTrue(ok)
            save_wake_word_config(cfg, cfg_path)
            loaded = load_wake_word_config(cfg_path)
            self.assertIsNotNone(loaded.get_alias("Hey Computer"))

    def test_circular_audio_buffer_wraparound(self):
        buf = CircularAudioBuffer(max_seconds=1.0, sample_rate=10)
        buf.append(np.arange(6, dtype=np.float32))
        buf.append(np.arange(6, 14, dtype=np.float32))
        np.testing.assert_array_equal(buf.get_recent(0.5), np.arange(9, 14, dtype=np.float32))
        np.testing.assert_array_equal(buf.get_recent(2.0), np.arange(4, 14, dtype=np.float32))

    def test_resample_to_16k_mono(self):
        stereo_48k = np.ones((4800, 2), dtype=np.float32) * 0.5
        out = resample_to_16k_mono(stereo_48k, 48000)
        self.assertEqual(out.ndim, 1)
        self.assertEqual(len(out), 1600)

    def test_audio_ownership_handoff(self):
        mgr = AudioOwnershipManager()
        self.assertTrue(mgr.acquire("idle_wake", timeout=0.5))
        released = threading.Event()

        def _stt_thread():
            if mgr.acquire("stt_listen", timeout=2.0):
                released.set()
                mgr.release("stt_listen")

        t = threading.Thread(target=_stt_thread)
        t.start()
        time.sleep(0.05)
        self.assertTrue(mgr.is_yield_requested("idle_wake"))
        mgr.release("idle_wake")
        t.join(timeout=2.0)
        self.assertTrue(released.is_set())
        self.assertIsNone(mgr.owner)


class TestSherpaOnnxWakeWordEngine(unittest.TestCase):
    def test_sherpa_engine_init_and_silence_rejection(self):
        cfg = WakeWordConfig(engine="sherpa_onnx")
        cfg.ensure_default_aliases()
        kws = SherpaOnnxKWS(model_dir=cfg.sherpa_model_dir, num_threads=1)
        active = kws.initialize(cfg.aliases)
        self.assertEqual([a.phrase for a in active], ["Hey Luna", "Hey Babe", "Hey Bro"])

        # Silence / zero frames must never trigger
        for _ in range(10):
            scores = kws.score_frame(np.zeros(1280, dtype=np.float32), active)
            self.assertEqual(scores, {})

    def test_engine_error_recovery_on_missing_model_dir(self):
        cfg = WakeWordConfig(engine="sherpa_onnx", sherpa_model_dir="models/nonexistent_dir")
        cfg.ensure_default_aliases()
        engine = WakeWordEngine(config=cfg, ownership=AudioOwnershipManager())
        engine.initialize()
        self.assertEqual(engine.state, WakeWordState.ERROR)
        self.assertEqual(engine.active_aliases, [])

    def test_vad_alone_never_triggers_without_kws_match(self):
        cfg = WakeWordConfig(engine="sherpa_onnx", enabled=True)
        cfg.ensure_default_aliases()
        engine = WakeWordEngine(config=cfg, ownership=AudioOwnershipManager())
        engine.initialize()

        frames = [np.ones(1280, dtype=np.float32) * 0.1 for _ in range(5)]
        idx = 0

        def _read_frame(timeout=0.2):
            nonlocal idx
            if idx < len(frames):
                f = frames[idx]
                idx += 1
                return f
            engine.stop()
            return None

        engine.capture.start = MagicMock(return_value=True)
        engine.capture.stop = MagicMock()
        engine.capture.is_healthy = MagicMock(return_value=True)
        engine.capture.read_frame = _read_frame
        engine.vad_gate.frame_speech_probability = MagicMock(return_value=(True, 0.95))
        engine.kws.score_frame = MagicMock(return_value={})

        evt = engine.listen_for_wake()
        self.assertIsNone(evt)

    def test_two_stage_detection_cooldown_and_buffered_handoff(self):
        cfg = WakeWordConfig(
            engine="sherpa_onnx",
            enabled=True,
            verification_enabled=True,
            cooldown_sec=0.1,
            pre_roll_sec=0.5,
            post_wake_tail_sec=0.16,
        )
        cfg.ensure_default_aliases()
        states = []
        engine = WakeWordEngine(
            config=cfg,
            ownership=AudioOwnershipManager(),
            on_state_change=lambda old, new, reason: states.append(new),
        )
        engine.initialize()

        frames = [np.ones(1280, dtype=np.float32) * 0.15 for _ in range(5)]
        idx = 0

        def _read_frame(timeout=0.2):
            nonlocal idx
            if idx < len(frames):
                f = frames[idx]
                idx += 1
                return f
            return None

        engine.capture.start = MagicMock(return_value=True)
        engine.capture.stop = MagicMock()
        engine.capture.is_healthy = MagicMock(return_value=True)
        engine.capture.read_frame = _read_frame
        engine.vad_gate.frame_speech_probability = MagicMock(return_value=(True, 0.9))
        engine.vad_gate.window_speech_ratio = MagicMock(return_value=0.8)
        engine.kws.score_frame = MagicMock(return_value={"Hey Luna": 1.0})

        evt = engine.listen_for_wake()
        self.assertIsNotNone(evt)
        self.assertEqual(evt.alias, "Hey Luna")
        self.assertTrue(evt.verified)
        self.assertGreater(len(evt.audio_buffer), 0)
        self.assertIn(WakeWordState.IDLE_LISTENING, states)
        self.assertIn(WakeWordState.POTENTIAL_WAKE_DETECTED, states)
        self.assertIn(WakeWordState.VERIFYING_WAKE_WORD, states)
        self.assertIn(WakeWordState.VOICE_SESSION_ACTIVE, states)

        engine.notify_response_playback()
        self.assertEqual(engine.state, WakeWordState.RESPONSE_PLAYBACK)
        engine.notify_voice_session_ended()
        self.assertEqual(engine.state, WakeWordState.COOLDOWN)


if __name__ == "__main__":
    unittest.main()
