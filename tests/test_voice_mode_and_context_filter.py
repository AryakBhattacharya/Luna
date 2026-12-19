import sys
import unittest
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from audio.audio_telemetry import AudioAnalyzer
from engine.context_filter import ContextRelevanceFilter
from engine.conversation_manager import ConversationManager
from ui.components.voice_stage import VoiceStageWorkspace
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestVoiceModeAndContextFilter(unittest.TestCase):
    def test_voice_stage_cc_toggle_and_back_signal(self):
        az = AudioAnalyzer()
        stage = VoiceStageWorkspace(audio_analyzer=az, embedded=False, cc_enabled=True)
        self.assertTrue(stage.is_cc_enabled())
        self.assertFalse(stage.caption_card.isHidden())

        toggled_values = []
        stage.cc_toggled.connect(toggled_values.append)

        # Toggle CC off via button click
        stage.cc_btn.click()
        self.assertFalse(stage.is_cc_enabled())
        self.assertTrue(stage.caption_card.isHidden())
        self.assertEqual(toggled_values, [False])

        # Toggle CC back on
        stage.cc_btn.click()
        self.assertTrue(stage.is_cc_enabled())
        self.assertFalse(stage.caption_card.isHidden())
        self.assertEqual(toggled_values, [False, True])

        # Back button emits stop_requested
        stop_calls = []
        stage.stop_requested.connect(lambda: stop_calls.append(True))
        stage.back_btn.click()
        self.assertEqual(stop_calls, [True])

    def test_main_window_voice_mode_full_transition_and_cc_persistence(self):
        from ui.main_window import MainWindow

        mock_ctrl = MagicMock()
        mock_ctrl.audio_analyzer = AudioAnalyzer()
        mock_ctrl.get_voice_settings.return_value = ("profile:Default", "cpu", False, "")
        mock_ctrl.get_session_model.return_value = None
        mock_ctrl.is_voice_ready.return_value = True
        mock_ctrl.manager = MagicMock()
        mock_ctrl.manager.list_sessions.return_value = []
        mock_ctrl.manager.current_session_id = "s1"
        mock_ctrl.manager.llm.get_active_model.return_value = None
        mock_ctrl.manager.active_workspace = ""
        mock_ctrl.manager.memory_store = MemoryStore(":memory:")
        mock_ctrl.manager.state = {
            "dominance_level": 0.5,
            "trust_level": 0.5,
            "recent_resistance_level": 0.2,
            "directive_success_rate": 0.5,
            "pattern_confidence_global": 0.5,
            "warmth_recovery_rate": 0.5,
            "self_doubt_trigger_rate": 0.2,
            "ambiguity_stall_probability": 0.2,
            "insight_receptiveness": 0.5,
            "interaction_days": 1,
            "responds_to_pressure": True,
            "proactivity_enabled": True,
        }
        mock_ctrl.manager.pattern_memory = {"conversation_count": 0}
        mock_ctrl.manager.dynamic_state_manager.snapshot.return_value = {
            "curiosity_level": 0.5,
            "engagement_level": 0.5,
            "proactivity_eligibility": False,
        }

        settings = QSettings("Luna", "LunaDesktop")
        settings.setValue("voice/closed_captions_enabled", True)

        with patch("ui.main_window.UIController", return_value=mock_ctrl):
            win = MainWindow()
            try:
                # Prevent actual audio recording/thread in test
                win.handle_voice = MagicMock()

                # Add existing chat message and unsent draft text
                win.add_message("Hello Luna", True)
                win.input.setPlainText("unsent draft message")
                initial_count = win.chat_layout.count()

                # Enter voice mode
                win._enter_voice_mode()
                self.assertTrue(win.is_voice_mode_active())
                self.assertEqual(win.chat_mode_stack.currentIndex(), 1)
                self.assertTrue(win.chat_regular_widget.isHidden())
                self.assertFalse(win.voice_stage_ws.isHidden())

                # Disable CC and verify persistence
                win.voice_stage_ws.cc_btn.click()
                self.assertFalse(win.voice_stage_ws.is_cc_enabled())
                self.assertFalse(win._load_voice_cc_preference())

                # Exit voice mode -> regular chat restored with history & unsent draft intact
                win._exit_voice_mode()
                self.assertFalse(win.is_voice_mode_active())
                self.assertEqual(win.chat_mode_stack.currentIndex(), 0)
                self.assertFalse(win.chat_regular_widget.isHidden())
                self.assertEqual(win.chat_layout.count(), initial_count)
                self.assertEqual(win.input.toPlainText(), "unsent draft message")

                # Re-enter voice mode -> CC preference persisted as False
                win._enter_voice_mode()
                self.assertFalse(win.voice_stage_ws.is_cc_enabled())
                win._exit_voice_mode()
            finally:
                settings.setValue("voice/closed_captions_enabled", True)
                win.close()

    def _build_seeded_manager(self) -> ConversationManager:
        store = MemoryStore(":memory:")
        store.update_profile({
            "name": "Arya",
            "role": "AI Engineer",
            "goals": "Build satellite imagery models",
            "response_style": "Direct and concise",
            "custom_instructions": "Avoid fluff.",
        })
        store.set_fact("research", "satellite imagery segmentation", category="project", source="manual")

        s1 = store.create_session("Gemini Zodiac")
        store.add_message("user", "Tell me about the Gemini zodiac sign and Castor and Pollux.", session_id=s1)
        store.add_memory_evidence(
            s1,
            "We discussed Gemini zodiac mythology with Castor and Pollux.",
            topic="Gemini zodiac mythology",
            confidence=0.9,
        )

        cm = ConversationManager()
        cm.memory_store = store
        cm.current_session_id = store.create_session("New Chat")
        cm.history = []
        return cm

    def test_general_question_does_not_leak_unrelated_history_or_profile(self):
        cm = self._build_seeded_manager()
        msgs = cm._build_deep_messages("Explain how black holes form.")
        sys_prompt = msgs[0]["content"]

        self.assertNotIn("AI Engineer", sys_prompt)
        self.assertNotIn("satellite imagery", sys_prompt)
        self.assertNotIn("Castor and Pollux", sys_prompt)
        # Silent interaction preferences remain available
        self.assertIn("Direct and concise", sys_prompt)

    def test_general_zodiac_question_does_not_assume_gemini(self):
        cm = self._build_seeded_manager()
        msgs = cm._build_deep_messages("Tell me about the mythology behind zodiac signs.")
        sys_prompt = msgs[0]["content"]

        self.assertNotIn("Castor and Pollux", sys_prompt)
        self.assertNotIn("Gemini zodiac", sys_prompt)

    def test_ambiguous_followup_triggers_clarification_instead_of_guessing(self):
        cm = self._build_seeded_manager()
        msgs = cm._build_deep_messages("Tell me about the mythology behind these zodiac signs.")
        sys_prompt = msgs[0]["content"]

        self.assertNotIn("Castor and Pollux", sys_prompt)
        self.assertIn("Ambiguity Note:", sys_prompt)

    def test_explicit_reference_retrieves_relevant_memory(self):
        cm = self._build_seeded_manager()
        msgs = cm._build_deep_messages(
            "Continue from where we stopped on the Gemini zodiac mythology we discussed earlier."
        )
        sys_prompt = msgs[0]["content"]

        self.assertIn("Castor and Pollux", sys_prompt)
        self.assertNotIn("Ambiguity Note:", sys_prompt)

    def test_continue_ongoing_project_retrieves_project_context(self):
        cm = self._build_seeded_manager()
        msgs = cm._build_deep_messages("Let's continue my satellite imagery project.")
        sys_prompt = msgs[0]["content"]

        self.assertIn("satellite imagery", sys_prompt)
        self.assertIn("AI Engineer", sys_prompt)


if __name__ == "__main__":
    unittest.main()
