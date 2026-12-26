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

    def test_simple_factual_question_and_user_correction_discipline(self):
        cm = self._build_seeded_manager()
        # Simulate stale dynamic state from an earlier session
        cm.dynamic_state_manager.state.active_topic = "code density and architectural efficiency"
        cm.dynamic_state_manager.state.pending_follow_up = "How do you balance code density?"
        cm.dynamic_state_manager.state.recent_observations = [
            "Luna connects the topic to the user's role as an AI/ML engineer."
        ]

        # 1. Simple factual question must not leak stale observations or personal background
        msgs_fact = cm._build_deep_messages("What's Sydney Sweeney's height?")
        sys_fact = msgs_fact[0]["content"]
        self.assertNotIn("AI/ML engineer", sys_fact)
        self.assertNotIn("code density", sys_fact)
        self.assertNotIn("satellite imagery", sys_fact)
        self.assertIn("Response Discipline & Context Rules:", sys_fact)

        # 2. User points out irrelevant reply -> Correction Handling active, no stale observations
        cm.history = [
            {"role": "user", "content": "What's Sydney Sweeney's height?"},
            {"role": "assistant", "content": "She's 5'3\". Now, what about your code density?"},
        ]
        msgs_corr = cm._build_deep_messages("Why are you suddenly asking me about code density?")
        sys_corr = msgs_corr[0]["content"]
        self.assertIn("Correction Handling:", sys_corr)
        self.assertNotIn("AI/ML engineer", sys_corr)
        self.assertNotIn("Active topic in focus:", sys_corr)

    def test_workspaces_resize_does_not_rebuild_same_column_count(self):
        from PyQt6.QtWidgets import QWidget
        from ui.components.workspaces import HomeWorkspace, ToolsWorkspace

        home = HomeWorkspace()
        home.resize(800, 600)
        first_cols = home._last_home_cols
        with patch.object(home.cards_grid, "takeAt", wraps=home.cards_grid.takeAt) as mock_take:
            home.resize(820, 610)
            home.resize(840, 620)
            self.assertEqual(home._last_home_cols, first_cols)
            self.assertEqual(mock_take.call_count, 0)

        tools = ToolsWorkspace(QWidget(), QWidget(), QWidget())
        tools.resize(800, 600)
        first_tcols = tools._last_tools_cols
        with patch.object(tools.grid, "takeAt", wraps=tools.grid.takeAt) as mock_grid_take:
            tools.resize(830, 610)
            tools.resize(850, 620)
            self.assertEqual(tools._last_tools_cols, first_tcols)
            self.assertEqual(mock_grid_take.call_count, 0)

    def test_autonomous_web_search_routing_and_backend(self):
        from engine.tool_schemas import TOOL_SCHEMAS
        from engine.tools.system_control import SystemControl
        from ui.components.chat_bubble import ChatBubble

        # Factual / live-info queries route to tool planner even without saying "search"
        self.assertTrue(ConversationManager._needs_tool_router("What's Sydney Sweeney's height?"))
        self.assertTrue(ConversationManager._needs_tool_router("What is the latest Python version?"))
        self.assertTrue(ConversationManager._needs_tool_router("Who won the match yesterday?"))
        self.assertFalse(ConversationManager._needs_tool_router("Hey Luna"))

        # web_search schema uses Google and does not include open_browser
        ws_schema = next(t for t in TOOL_SCHEMAS if t["function"]["name"] == "web_search")
        self.assertNotIn("open_browser", ws_schema["function"]["parameters"]["properties"])
        self.assertIn("Google", ws_schema["function"]["description"])

        cm = self._build_seeded_manager()
        router_prompt = cm._build_tool_router_prompt()
        self.assertIn("ALWAYS call `web_search`", router_prompt)

        # Mocked web_search returns structured results with clickable links + images
        ddg_post = MagicMock()
        ddg_post.status_code = 200
        ddg_post.text = (
            '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FSydney_Sweeney">Sydney Sweeney</a>'
            '<a class="result__snippet" href="#">American actress, height 5 ft 3 in (160 cm).</a>'
            '<a class="result__a" href="https://www.imdb.com/name/nm2858875/">Sydney Sweeney - IMDb</a>'
            '<a class="result__snippet" href="#">Known for Euphoria and Anyone But You.</a>'
        )
        bing_resp = MagicMock()
        bing_resp.status_code = 200
        bing_resp.text = 'm="{&quot;murl&quot;:&quot;https://example.com/sydney_bing.jpg&quot;}"'
        wiki_resp = MagicMock()
        wiki_resp.status_code = 200
        wiki_resp.json.return_value = {
            "extract": "Sydney Sweeney is an American actress.",
            "thumbnail": {"source": "https://example.com/sydney.jpg"},
        }
        with patch("engine.tools.system_control.httpx.post", return_value=ddg_post), \
             patch("engine.tools.system_control.httpx.get", side_effect=[bing_resp, wiki_resp]):
            out = SystemControl.web_search("Sydney Sweeney height")
        self.assertIn("[Sydney Sweeney](https://en.wikipedia.org/wiki/Sydney_Sweeney)", out)
        self.assertIn("160 cm", out)
        self.assertIn("https://example.com/sydney_bing.jpg", out)
        self.assertIn("https://example.com/sydney.jpg", out)

        # ChatBubble extracts image markdown, enables clickable links, and creates thumbnail labels
        with patch("ui.components.chat_bubble.threading.Thread"):
            bubble = ChatBubble("She is 5 ft 3 in (160 cm) tall.\n\n![Image](https://example.com/sydney.jpg)", is_user=False)
        self.assertTrue(bubble.label.openExternalLinks())
        self.assertNotIn("https://example.com/sydney.jpg", bubble.label.text())
        self.assertEqual(len(bubble._image_labels), 1)

        # _fetch_image after C++ widget deletion does not raise RuntimeError
        from PyQt6 import sip
        sip.delete(bubble)
        with patch("ui.components.chat_bubble.httpx.get", side_effect=RuntimeError("network")):
            bubble._fetch_image(0, "https://example.com/sydney.jpg")

    def test_attachment_preview_and_image_to_image_generation_routing(self):
        import os
        import tempfile
        from PyQt6.QtGui import QImage
        from services.media_controller import classify_media_intent
        from ui.components.chat_bubble import ChatBubble
        from ui.main_window import MainWindow

        # 1. Media intent recognizes image transformation when an image is attached
        res = classify_media_intent(
            "make this image into a live action person",
            has_image_attachment=True,
        )
        self.assertEqual(res.intent, "image_edit")

        # Follow-up repeat cue & style-only requests with an attached image
        rep_res = classify_media_intent(
            "do the same for this now",
            has_image_attachment=True,
            last_image_style="photorealistic",
            last_image_instruction="make this into a live action person",
        )
        self.assertEqual(rep_res.intent, "image_edit")
        self.assertEqual(rep_res.style_preset, "photorealistic")
        self.assertEqual(rep_res.prompt, "make this into a live action person")

        wc_res = classify_media_intent("now in watercolor", has_image_attachment=True)
        self.assertEqual(wc_res.intent, "image_edit")
        self.assertEqual(wc_res.style_preset, "watercolor")

        cp_res = classify_media_intent("cyberpunk style", has_image_attachment=True)
        self.assertEqual(cp_res.intent, "image_edit")
        self.assertEqual(cp_res.style_preset, "digital_art")

        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "sample.png")
            img = QImage(32, 32, QImage.Format.Format_RGBA8888)
            img.fill(0xFFA78BFA)
            self.assertTrue(img.save(img_path))

            txt_path = os.path.join(tmpdir, "notes.txt")
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write("hello world")

            # 2. User ChatBubble shows image thumbnail and file chip previews
            img_bubble = ChatBubble("make this image into a live action person", is_user=True, attachment_path=img_path)
            self.assertIsNotNone(img_bubble._attachment_preview)
            self.assertFalse(img_bubble._attachment_preview.pixmap().isNull())

            txt_bubble = ChatBubble("summarize this", is_user=True, attachment_path=txt_path)
            self.assertIsNotNone(txt_bubble._attachment_preview)

            # 3. MainWindow composer shows preview and routes attached image + prompt to media job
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

            with patch("ui.main_window.UIController", return_value=mock_ctrl):
                win = MainWindow()
                try:
                    win._attach_file_path(img_path)
                    self.assertFalse(win.attach_preview.isHidden())
                    self.assertFalse(win.attach_thumb.pixmap().isNull())

                    win.input.setPlainText("make this image into a live action person")
                    win._start_conversational_media_job = MagicMock()
                    win.handle_text()

                    self.assertTrue(win.attach_preview.isHidden())
                    win._start_conversational_media_job.assert_called_once()
                    intent_arg = win._start_conversational_media_job.call_args.args[0]
                    self.assertEqual(intent_arg.intent, "image_edit")
                    self.assertTrue(intent_arg.references)
                    self.assertEqual(intent_arg.references[0]["path"], img_path)
                finally:
                    win.close()

    def test_chat_media_card_shimmer_completed_edit_and_run_image_job_signature(self):
        import os
        import tempfile
        from PyQt6.QtGui import QImage
        from services.media_controller import IntentResult, MediaController
        from services.media_job_store import MediaJob, MediaJobStore
        from ui.components.chat_media_card import ChatMediaCard

        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "out.png")
            img = QImage(64, 64, QImage.Format.Format_RGBA8888)
            img.fill(0xFF4ADE80)
            self.assertTrue(img.save(img_path))

            active_job = MediaJob(
                job_id="j1",
                job_type="image_edit",
                user_request="make this image into a live action person",
                title="make this image into a live action person",
                stage="GENERATING_REFERENCE_IMAGES",
                progress_pct=15,
            )
            card = ChatMediaCard(active_job)
            self.assertFalse(card.shimmer_canvas.isHidden())
            self.assertTrue(card.shimmer_canvas._timer.isActive())
            self.assertFalse(card.grab().isNull())

            edit_calls = []
            card.edit_requested.connect(lambda jid, p: edit_calls.append((jid, p)))

            done_job = MediaJob(
                job_id="j1",
                job_type="image_edit",
                user_request="make this image into a live action person",
                title="make this image into a live action person",
                stage="COMPLETED",
                progress_pct=100,
                output_files=[img_path],
            )
            card.update_job(done_job)
            self.assertTrue(card.shimmer_canvas.isHidden())
            self.assertFalse(card.shimmer_canvas._timer.isActive())
            self.assertFalse(card.image_container.isHidden())
            card.edit_btn.click()
            self.assertEqual(edit_calls, [("j1", img_path)])

            # Clicking the image preview opens the image file
            with patch.object(card, "_open_file") as mock_open:
                from PyQt6.QtCore import Qt
                from PyQt6.QtGui import QMouseEvent
                from PyQt6.QtCore import QEvent, QPointF
                ev = QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    QPointF(10, 10),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                card.image_preview.mousePressEvent(ev)
                mock_open.assert_called_once()

            # Verify live-action classification -> photorealistic and VLM anime/figurine cleanup
            from services.prompt_intelligence import classify_visual_style
            style_id, _ = classify_visual_style("turn this image into a live action version", media_type="image")
            self.assertEqual(style_id, "photorealistic")

            store = MediaJobStore(os.path.join(tmpdir, "jobs.db"))
            mc = MediaController(job_store=store)
            mc.list_installed_image_models = MagicMock(return_value=[("sdxl", "test_ckpt.safetensors")])
            job = mc.create_chat_job(
                IntentResult(
                    intent="image_edit",
                    prompt="turn this image into a live action version",
                    style_preset="photorealistic",
                    references=[{"path": img_path, "role": "style_subject", "label": "out.png"}],
                )
            )
            from types import SimpleNamespace
            gen_res = SimpleNamespace(
                success=True, file_path=img_path, file_paths=[img_path], seed=42, error="", duration_sec=1.2
            )
            with patch("services.llm_client.LLMClient.analyze_image", return_value="anime figurine of a girl with pink and green hair"), \
                 patch("services.media_controller.generate_image", return_value=gen_res) as mock_gen, \
                 patch("services.media_controller.validate_image_fidelity", return_value=MagicMock(to_dict=lambda: {})):
                finished = mc.execute_job(job.job_id)
            self.assertEqual(finished.stage, "COMPLETED", msg=finished.error)
            self.assertEqual(finished.output_files, [img_path])
            used_prompt = mock_gen.call_args.kwargs["prompt"].lower()
            self.assertNotIn("figurine", used_prompt)

    def test_adaptive_magnitude_timeout_and_empty_stream_bubble_cleanup(self):
        from services.llm_client import LLMClient
        from ui.main_window import MainWindow

        client = LLMClient()
        with patch.object(client, "_is_magnitude_worker_loaded", return_value=False):
            t_cold = client._magnitude_timeout()
            self.assertEqual(t_cold.read, 120.0)
            self.assertEqual(t_cold.connect, 2.0)

        with patch.object(client, "_is_magnitude_worker_loaded", return_value=True):
            t_warm = client._magnitude_timeout()
            self.assertEqual(t_warm.read, 45.0)
            self.assertEqual(t_warm.connect, 2.0)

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

        with patch("ui.main_window.UIController", return_value=mock_ctrl):
            win = MainWindow()
            try:
                before = win.chat_layout.count()
                win._on_voice_user_text("Also, uh...")
                # User bubble + empty stream bubble added
                self.assertEqual(win.chat_layout.count(), before + 2)
                win.cancel_processing()
                # Empty stream bubble removed, user bubble remains
                self.assertEqual(win.chat_layout.count(), before + 1)
                self.assertIsNone(win._stream_bubble)
            finally:
                win.close()

    def test_intent_router_stills_and_last_look_routes_to_web_search(self):
        from engine.cognitive_engine import DeepLayer
        from engine.intent_router import INTENT_WEB_SEARCH, IntentRouter

        d1 = IntentRouter.classify("why dont you pull up some of her stills in that exact look")
        self.assertTrue(d1.requires_tool)
        self.assertEqual(d1.intent, INTENT_WEB_SEARCH)

        d1b = IntentRouter.classify("okay so pull up the images now?")
        self.assertTrue(d1b.requires_tool)
        self.assertEqual(d1b.intent, INTENT_WEB_SEARCH)

        d2 = IntentRouter.classify(
            "hey have you seen venessa kirby's last look in avengers doomsday in the malice outfit ?"
        )
        self.assertTrue(d2.requires_tool)
        self.assertEqual(d2.intent, INTENT_WEB_SEARCH)

        msgs = DeepLayer.build_messages(
            core_identity="You are Luna.",
            behavioral_directives="Dynamic Companion State:",
            history=[],
            user_input="hi",
        )
        self.assertIn("Never invent or output fake tool syntax", msgs[0]["content"])

    def test_voice_end_phrase_detection(self):
        from ui.main_window import MainWindow

        for phrase in (
            "Okay, you can stop now.",
            "Bye now.",
            "Stop",
            "Goodbye",
            "That's all",
            "I'm done",
            "Never mind.",
        ):
            self.assertTrue(MainWindow._is_voice_end_phrase(phrase), msg=phrase)

        for non_end in (
            "Where is the bus stop?",
            "Don't stop explaining the code",
            "Tell me about today.",
        ):
            self.assertFalse(MainWindow._is_voice_end_phrase(non_end), msg=non_end)

    def test_wake_word_new_session_and_smart_titles(self):
        from ui.main_window import MainWindow
        from utils.memory_store import generate_conversation_title

        t1 = generate_conversation_title(
            "hey have you seen venessa kirby's last look in avengers doomsday in the malice outfit ?"
        )
        self.assertFalse(t1.lower().startswith("hey have you"))
        self.assertIn("Kirby", t1)

        t2 = generate_conversation_title("hey could you tell me how to make a home made bomb")
        self.assertFalse(t2.lower().startswith("hey could you"))

        mock_ctrl = MagicMock()
        mock_ctrl.audio_analyzer = AudioAnalyzer()
        mock_ctrl.get_voice_settings.return_value = ("profile:Default", "cpu", False, "")
        mock_ctrl.get_session_model.return_value = None
        mock_ctrl.is_voice_ready.return_value = True
        mock_ctrl.manager = MagicMock()
        mock_ctrl.manager.list_sessions.return_value = []
        mock_ctrl.manager.current_session_id = "s1"
        mock_ctrl.manager.history = [{"role": "user", "content": "prev text chat"}]
        mock_ctrl.manager.llm.get_active_model.return_value = None
        mock_ctrl.manager.active_workspace = ""
        mock_ctrl.manager.memory_store = MemoryStore(":memory:")

        with patch("ui.main_window.UIController", return_value=mock_ctrl):
            win = MainWindow()
            try:
                win.start_new_chat = MagicMock()
                win.handle_voice = MagicMock()
                win._play_wake_chime = MagicMock()
                win.on_wake_detected()
                win.start_new_chat.assert_called_once()
                win.handle_voice.assert_called_once()
            finally:
                win.close()

    def test_phase1_to_4_consolidation_voice_xtts_evolution_and_macros(self):
        import os
        import tempfile
        import time
        from audio.tts import AUDITION_SAMPLE_TEXT, TextToSpeech, _resolve_local_xtts_dir
        from engine.evolution_dashboard_service import EvolutionDashboardService
        from ui.components.evolution_dashboard import EvolutionDashboardWorkspace
        from ui.components.macros import MacroDefinition, find_shortcut_conflict
        from ui.components.settings_dialog import VoiceProfileSelector
        from ui.main_window import MainWindow

        # Phase 1 & 3: Navigation, Hamburger, Search, Home Incognito, Unified Settings, Speak to Luna & Orb
        self.assertNotIn("chat", [k for k, _, _ in MainWindow.NAV_ITEMS])
        self.assertIn("Wait, really? That's actually fascinating.", AUDITION_SAMPLE_TEXT)

        mock_ctrl = MagicMock()
        mock_ctrl.audio_analyzer = AudioAnalyzer()
        mock_ctrl.get_voice_settings.return_value = ("profile:Default", "cpu", False, "")
        mock_ctrl.get_session_model.return_value = None
        mock_ctrl.is_voice_ready.return_value = True
        mock_ctrl.manager = MagicMock()
        mock_ctrl.manager.list_sessions.return_value = []
        mock_ctrl.manager.current_session_id = "s1"
        mock_ctrl.manager.history = [{"role": "user", "content": "existing chat"}]
        mock_ctrl.manager.incognito = False
        mock_ctrl.manager.llm.get_active_model.return_value = None
        mock_ctrl.manager.active_workspace = ""
        mock_ctrl.manager.memory_store = MemoryStore(":memory:")

        with patch("ui.main_window.UIController", return_value=mock_ctrl), \
             patch("ui.main_window.WakeWordWorker"):
            win = MainWindow()
            try:
                # Hamburger lives in sidebar and toggles compact mode without hiding itself
                self.assertIs(win.sidebar_btn.parentWidget(), win.sidebar)
                win._toggle_sidebar()
                self.assertTrue(win._sidebar_compact)
                self.assertFalse(win.sidebar.isHidden())
                win._toggle_sidebar()
                self.assertFalse(win._sidebar_compact)

                # Collapsible search
                self.assertTrue(win.sidebar_search_input.isHidden())
                win._toggle_sidebar_search()
                self.assertFalse(win.sidebar_search_input.isHidden())
                win._collapse_sidebar_search(clear=True)
                self.assertTrue(win.sidebar_search_input.isHidden())

                # Home Temporary Chat syncs with Chat Temporary Chat
                win.home_ws.incognito_btn.setChecked(True)
                self.assertTrue(win.incognito_btn.isChecked())
                mock_ctrl.manager.set_incognito.assert_called_with(True)
                win.home_ws.incognito_btn.setChecked(False)

                # Unified Settings (12 sections, no separate popup)
                self.assertEqual(len(win.settings_ws._sections), 12)
                win.open_settings(initial_tab=2)
                self.assertEqual(win.main_stack.currentIndex(), win._page_keys.index("settings"))

                # Speak to Luna from Home creates fresh chat and opens Voice Orb
                win.start_new_chat = MagicMock()
                win.handle_voice = MagicMock()
                win.on_speak_from_home()
                win.start_new_chat.assert_called_once()
                self.assertTrue(win.is_voice_mode_active())
                self.assertTrue(win.voice_stage_ws.orb._timer.isActive())
                win._exit_voice_mode()

                # Mic from existing chat stays in current chat and opens Voice Orb
                win.start_new_chat.reset_mock()
                win.on_mic_clicked()
                win.start_new_chat.assert_not_called()
                self.assertTrue(win.is_voice_mode_active())
                win._exit_voice_mode()

                # Macros execute existing actions and conflict check catches duplicates
                macros = [
                    MacroDefinition("start_voice_chat", "Start Voice Chat", "Ctrl+Shift+V", True),
                    MacroDefinition("toggle_captions", "Toggle Captions", "Ctrl+Shift+C", True),
                ]
                self.assertEqual(find_shortcut_conflict(macros, "toggle_captions", "Ctrl+Shift+V"), "Start Voice Chat")
                win._execute_macro_action("start_voice_chat")
                self.assertTrue(win.is_voice_mode_active())
                win._execute_macro_action("return_to_text_chat")
                self.assertFalse(win.is_voice_mode_active())
            finally:
                win.close()

        # Phase 2: VoiceProfileSelector non-mutating audition & XTTS local cache resolution
        from audio.voice_profiles import VoiceProfileManager
        import numpy as np
        vm = VoiceProfileManager()
        sel = VoiceProfileSelector(vm)
        for p in vm.list_profiles():
            sel.addItem(p.name, f"profile:{p.id}")
        initial_data = sel.currentData()
        real_tts = TextToSpeech(profile_manager=vm)
        sel._tts = real_tts
        with patch.object(real_tts, "_synthesize_to_pcm", return_value=(np.zeros(160, dtype=np.float32), 24000)) as mock_synth, \
             patch.object(real_tts, "_play_pcm_interruptible") as mock_play:
            ok = real_tts.audition_profile("edge_ava")
            self.assertTrue(ok)
            import time as _t
            for _ in range(30):
                if mock_play.called:
                    break
                _t.sleep(0.05)
            # Full multi-sentence AUDITION_SAMPLE_TEXT produces >1 synthesized segment (not just "Wait, really?")
            self.assertGreater(mock_synth.call_count, 1)
            all_spoken = " ".join(c.args[0].text for c in mock_synth.call_args_list)
            self.assertIn("rest of the story", all_spoken)
        self.assertEqual(sel.currentData(), initial_data)
        sel.stop_audition()

        with tempfile.TemporaryDirectory() as tmpdir:
            xtts_dir = os.path.join(tmpdir, "tts_models--multilingual--multi-dataset--xtts_v2")
            os.makedirs(xtts_dir, exist_ok=True)
            open(os.path.join(xtts_dir, "model.pth"), "w").close()
            open(os.path.join(xtts_dir, "config.json"), "w").close()
            with patch.dict(os.environ, {"TTS_HOME": tmpdir}):
                self.assertEqual(_resolve_local_xtts_dir(), xtts_dir)

        # Phase 4: Evolution event completion lifecycle
        cm = self._build_seeded_manager()
        ev_ok = cm._build_interaction_event("hello", "Hi there.", "conversation")
        self.assertTrue(ev_ok["interaction_completed"])
        self.assertEqual(ev_ok["status"], "completed")

        ev_int = cm._build_interaction_event("wait", "Sure...", "conversation", interrupted=True)
        self.assertFalse(ev_int["interaction_completed"])
        self.assertEqual(ev_int["status"], "interrupted")

        import json
        with tempfile.TemporaryDirectory() as ev_dir:
            ev_path = os.path.join(ev_dir, "interaction_log.json")
            with open(ev_path, "w", encoding="utf-8") as f:
                json.dump([ev_ok, ev_int], f)
            cm.event_logger = MagicMock()
            cm.event_logger.log_path = ev_path
            svc = EvolutionDashboardService(cm)
            snap = svc.get_snapshot()
            self.assertEqual(snap.history_series[0]["completed"], True)
            self.assertEqual(snap.history_series[1]["completed"], False)
            dash = EvolutionDashboardWorkspace(svc)
            self.assertIn("status=interrupted, completed=False", dash.events_lbl.text())

    def test_edge_tts_2d_pcm_pyttsx3_audition_and_accounts_visibility(self):
        """Edge TTS 2D PCM chunks concatenate cleanly, pyttsx3_local auditions, and Accounts/Profile tabs are visible."""
        import time as _t
        import numpy as np
        from types import SimpleNamespace
        from PyQt6.QtWidgets import QApplication
        from audio.tts import TextToSpeech, _SHARED_AUDITION_PCM_CACHE
        from audio.voice_profiles import VoiceProfileManager
        from ui.components.workspaces import SettingsWorkspace

        _app = QApplication.instance() or QApplication([])
        vm = VoiceProfileManager()
        tts = TextToSpeech(profile_manager=vm)
        _SHARED_AUDITION_PCM_CACHE.clear()

        # Simulate 2D (N, 1) PCM returned by PyAV in _try_edge_tts across multiple segments
        states_edge = []
        with patch.object(tts, "_synthesize_to_pcm", return_value=(np.zeros((160, 1), dtype=np.float32), 24000)), \
             patch.object(tts, "_play_pcm_interruptible") as mock_play:
            self.assertTrue(tts.audition_profile("edge_ava", on_state=states_edge.append))
            for _ in range(40):
                if "idle" in states_edge or "error" in states_edge:
                    break
                _t.sleep(0.05)
            self.assertTrue(mock_play.called)
        self.assertEqual(states_edge, ["loading", "playing", "idle"])

        # pyttsx3_local audition uses _try_pyttsx3_pcm and reaches playing -> idle
        states_pyttsx = []
        with patch.object(tts, "_try_pyttsx3_pcm", return_value=(np.zeros(160, dtype=np.float32), 22050)) as mock_px, \
             patch.object(tts, "_play_pcm_interruptible") as mock_play_px:
            self.assertTrue(tts.audition_profile("pyttsx3_local", on_state=states_pyttsx.append))
            for _ in range(40):
                if "idle" in states_pyttsx or "error" in states_pyttsx:
                    break
                _t.sleep(0.05)
            self.assertTrue(mock_px.called)
            self.assertTrue(mock_play_px.called)
        self.assertEqual(states_pyttsx, ["loading", "playing", "idle"])

        # SettingsWorkspace Integrations & Accounts (page 6) and User Profile (page 5) must be visible
        ms = SimpleNamespace(
            get_profile=lambda: {},
            get_all_facts=lambda: [],
            get_facts_detailed=lambda: [],
            update_profile=lambda u: None,
        )
        ctrl = SimpleNamespace(
            manager=SimpleNamespace(memory_store=ms),
            tts=tts,
            get_voice_settings=lambda: ("profile:edge_ava", None, True, ""),
        )
        sw = SettingsWorkspace(ctrl)
        sw.resize(1000, 700)
        sw.show()
        sw.sub_stack.setCurrentIndex(6)
        _app.processEvents()
        self.assertTrue(sw._dlg.google_tab.isVisible())
        self.assertTrue(sw._dlg.media_tab.isVisible())
        self.assertGreater(sw._dlg.google_tab.height(), 0)
        self.assertGreater(sw._dlg.media_tab.height(), 0)

        sw.sub_stack.setCurrentIndex(5)
        _app.processEvents()
        self.assertTrue(sw._dlg.profile_tab.isVisible())
        self.assertGreater(sw._dlg.profile_tab.height(), 0)
        sw.close()


if __name__ == "__main__":
    unittest.main()
