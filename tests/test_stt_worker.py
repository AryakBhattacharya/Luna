import os
import unittest
from unittest.mock import patch

import numpy as np

from audio.stt import SpeechToText
from audio.tts_worker_client import shutdown_all_tts_workers


class TestSTTWorker(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutdown_all_tts_workers()

    def test_stt_worker_warm_and_transcribe_silence(self):
        with patch.dict(os.environ, {"LUNA_USE_STT_WORKER": "1"}):
            stt = SpeechToText(model_size="base", language="en")
            self.assertIsNone(stt.model)
            # 1 second of silence @ 16 kHz should return empty string without crashing
            audio = np.zeros(16000, dtype=np.float32)
            text = stt._transcribe_audio(audio)
            self.assertEqual(text, "")


if __name__ == "__main__":
    unittest.main()
