import os
import unittest
from unittest.mock import patch

from audio.speech_prep import SpeechPrepPipeline
from audio.stt import SpeechToText
from audio.tts import TextToSpeech
from audio.voice_profiles import VoiceProfileManager


class TestVoicePipelineSmoke(unittest.TestCase):
    def test_stt_language_normalization_and_hallucination_filter(self):
        with patch("audio.stt.WhisperModel"):
            stt_en = SpeechToText(language="en")
            self.assertEqual(stt_en.language, "en")
            self.assertFalse(stt_en._is_hallucination("Hello Luna, check my calendar."))
            # Non-ASCII gibberish rejected in English mode
            self.assertTrue(stt_en._is_hallucination("你好世界你好世界"))
            # Repeated pattern rejected
            self.assertTrue(stt_en._is_hallucination("lalalalalalalala"))

            stt_auto = SpeechToText(language="auto")
            self.assertIsNone(stt_auto.language)
            # Non-ASCII valid text allowed when not locked to English
            self.assertFalse(stt_auto._is_hallucination("नमस्ते लूना"))

            stt_en.set_language("hi")
            self.assertEqual(stt_en.language, "hi")
            self.assertFalse(stt_en._is_hallucination("नमस्ते लूना"))

    def test_kokoro_model_resolution_and_voice_profiles(self):
        mgr = VoiceProfileManager()
        profiles = mgr.list_profiles()
        self.assertGreaterEqual(len(profiles), 1)
        default_prof = mgr.get_default_profile()
        self.assertTrue(default_prof.id)

        m_path, v_path = TextToSpeech._find_kokoro_files()
        if m_path and v_path:
            self.assertTrue(os.path.exists(m_path))
            self.assertTrue(os.path.exists(v_path))

        clean, segs = SpeechPrepPipeline.prepare("[warm] Good morning. Let's get started.")
        self.assertEqual(clean, "Good morning. Let's get started.")
        self.assertGreaterEqual(len(segs), 1)

    def test_audio_device_enumeration(self):
        import sounddevice as sd

        devices = sd.query_devices()
        self.assertIsInstance(list(devices), list)


if __name__ == "__main__":
    unittest.main()
