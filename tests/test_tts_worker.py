from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from unittest.mock import patch

import numpy as np

from audio.tts import TextToSpeech
from audio.tts_worker_client import TTSWorkerClient, shutdown_all_tts_workers


class TestTTSWorker(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutdown_all_tts_workers()

    def test_kokoro_worker_all_voices_and_recovery(self):
        client = TTSWorkerClient("kokoro_onnx")
        try:
            health = client.ping()
            self.assertTrue(health["ok"])
            self.assertEqual(health["engine"], "kokoro_onnx")

            warm_res = client.warm(timeout=30.0)
            self.assertTrue(warm_res["ok"])

            for vid, lang in [
                ("af_heart", "en-us"),
                ("af_bella", "en-us"),
                ("af_nicole", "en-us"),
                ("af_sarah", "en-us"),
                ("bf_emma", "en-gb"),
            ]:
                audio, sr = client.synthesize("Hello from Luna.", voice_id=vid, language=lang, speed=1.0)
                self.assertIsInstance(audio, np.ndarray)
                self.assertGreater(len(audio), 1000)
                self.assertEqual(sr, 24000)

            # Simulate worker crash -> verify automatic restart and recovery
            old_pid = client._proc.pid
            client._proc.kill()
            client._proc.wait(timeout=5.0)
            audio2, sr2 = client.synthesize("Recovered after crash.", voice_id="af_heart", language="en-us")
            self.assertGreater(len(audio2), 1000)
            self.assertEqual(sr2, 24000)
            self.assertNotEqual(client._proc.pid, old_pid)
        finally:
            client.shutdown()

    def test_kokoro_worker_concurrent_requests(self):
        client = TTSWorkerClient("kokoro_onnx")
        try:
            def _synth(i: int):
                return client.synthesize(f"Concurrent test {i}.", voice_id="af_bella", language="en-us")

            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(_synth, range(3)))
            self.assertEqual(len(results), 3)
            for audio, sr in results:
                self.assertGreater(len(audio), 1000)
                self.assertEqual(sr, 24000)
        finally:
            client.shutdown()

    def test_xtts_worker_maddie_and_starling(self):
        client = TTSWorkerClient("xtts_v2")
        try:
            warm_res = client.warm(timeout=120.0)
            self.assertTrue(warm_res["ok"])
            self.assertIn(warm_res["device"], ("cuda", "cpu"))

            for sample in ("audio/voices/Maddie.wav", "audio/voices/Starling.wav"):
                audio, sr = client.synthesize(
                    "Testing local XTTS cloning.",
                    language="en",
                    speed=1.0,
                    sample_path=os.path.abspath(sample),
                    timeout=60.0,
                )
                self.assertIsInstance(audio, np.ndarray)
                self.assertGreater(len(audio), 1000)
                self.assertEqual(sr, 24000)
        finally:
            client.shutdown()

    def test_tts_manager_routes_locally_without_edge_fallback(self):
        with patch.dict(os.environ, {"LUNA_USE_TTS_WORKER": "1"}):
            tts = TextToSpeech()
            with patch.object(tts, "_try_edge_tts", side_effect=AssertionError("Should not fall back to Edge TTS")):
                for pid in ("kokoro_heart", "kokoro_emma", "xtts_maddie"):
                    self.assertTrue(tts.set_active_profile(pid))
                    res = tts._synthesize_to_pcm("Local routing check.")
                    self.assertIsNotNone(res)
                    audio, sr = res
                    self.assertGreater(len(audio), 1000)
                    self.assertEqual(sr, 24000)


if __name__ == "__main__":
    unittest.main()
