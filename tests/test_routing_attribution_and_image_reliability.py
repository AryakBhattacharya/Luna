import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PyQt6.QtWidgets import QApplication

from services.llm_client import LLMClient
from services.media_controller import MediaController
from services.media_job_store import MediaJobStore
from services.prompt_fidelity import FidelityReport
from ui.components.chat_bubble import ChatBubble
from utils.memory_store import MemoryStore


class TestRoutingAttributionAndImageReliability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_pinned_9b_sufficient_ram_vs_insufficient_ram(self):
        client = LLMClient()
        model_9b = client.default_model
        client.set_active_model("magnitude", model_9b)

        # 1) Sufficient RAM (>= 1800 MB) -> routes to Magnitude, no fallback
        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=True), \
             patch.object(client, "_is_magnitude_worker_loaded", return_value=False), \
             patch.object(client, "_get_available_memory_mb", return_value=(2600.0, 6000.0)), \
             patch.object(client, "call_model", return_value=SimpleNamespace(content="Local reply")) as mock_call:
            out = client.generate_response([{"role": "user", "content": "hi"}])
            self.assertEqual(out, "Local reply")
            self.assertEqual(mock_call.call_args.args[0], "magnitude")
            attr = client.get_last_attribution()
            self.assertEqual(attr["provider"], "magnitude")
            self.assertEqual(attr["model"], model_9b)
            self.assertFalse(attr["fallback"])

        # 2) Insufficient RAM (1100 MB < 1800 MB) -> pinned model MUST NOT fall back to Gemini
        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=True), \
             patch.object(client, "_is_magnitude_worker_loaded", return_value=False), \
             patch.object(client, "_get_available_memory_mb", return_value=(1100.0, 6000.0)), \
             patch.object(client, "call_model") as mock_call_low:
            out_low = client.generate_response([{"role": "user", "content": "hi"}])
            self.assertFalse(mock_call_low.called)
            self.assertIn("could not run", out_low)
            self.assertIn("insufficient free memory", out_low)
            attr_low = client.get_last_attribution()
            self.assertTrue(attr_low["error"])
            self.assertEqual(attr_low["provider"], "magnitude")

            # Streaming behaves consistently
            stream_out = "".join(client.generate_response_stream([{"role": "user", "content": "hi"}]))
            self.assertIn("could not run", stream_out)
            self.assertIn("insufficient free memory", stream_out)

    def test_auto_routing_fallback_and_attribution(self):
        client = LLMClient()
        client.set_active_model(None, None)  # Auto (Split-Brain)

        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=False), \
             patch.object(client, "call_model", return_value=SimpleNamespace(content="Cloud fallback reply")) as mock_call:
            out = client.generate_response([{"role": "user", "content": "hi"}])
            self.assertEqual(out, "Cloud fallback reply")
            self.assertEqual(mock_call.call_args.args[0], "gemini")
            attr = client.get_last_attribution()
            self.assertEqual(attr["provider"], "gemini")
            self.assertTrue(attr["fallback"])
            self.assertIn("Gemini", attr["display_name"])

        # Streaming fallback
        fake_chunk = SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Streamed fallback"))])
        fake_openai = MagicMock()
        fake_openai.chat.completions.create.return_value = [fake_chunk]
        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=False), \
             patch.object(client, "_get_client", return_value=fake_openai):
            chunks = list(client.generate_response_stream([{"role": "user", "content": "hi"}]))
            self.assertEqual("".join(chunks), "Streamed fallback")
            attr_s = client.get_last_attribution()
            self.assertEqual(attr_s["provider"], "gemini")
            self.assertTrue(attr_s["fallback"])

    def test_chat_bubble_and_memory_store_attribution_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "mem.db")
            ms = MemoryStore(db_path=db_path)
            sid = ms.create_session("Attribution Test")
            meta = {
                "provider": "gemini",
                "model": "gemini-3.1-flash-lite",
                "display_name": "Gemini 3.1 Flash Lite",
                "fallback": True,
            }
            ms.add_message("user", "Hello", session_id=sid)
            ms.add_message("assistant", "Hi there", session_id=sid, metadata=meta)

            # Reopen DB to simulate app restart
            ms2 = MemoryStore(db_path=db_path)
            msgs = ms2.get_session_messages(sid)
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[0]["metadata"], {})
            self.assertEqual(msgs[1]["metadata"], meta)

            user_bubble = ChatBubble(msgs[0]["content"], is_user=True, model_meta=meta)
            self.assertIsNone(user_bubble.attr_btn)

            asst_bubble = ChatBubble(msgs[1]["content"], is_user=False, model_meta=msgs[1]["metadata"])
            self.assertIsNotNone(asst_bubble.attr_btn)
            self.assertFalse(asst_bubble.attr_btn.isHidden())
            self.assertIn("Generated by · Gemini 3.1 Flash Lite (Fallback)", asst_bubble.attr_btn.text())
            self.assertTrue(asst_bubble.attr_detail_lbl.isHidden())
            asst_bubble._toggle_attribution_details()
            self.assertFalse(asst_bubble.attr_detail_lbl.isHidden())
            self.assertIn("Provider: gemini", asst_bubble.attr_detail_lbl.text())

    def test_image_fidelity_failure_contextual_prompt_and_distinct_retry(self):
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmpdir:
            store = MediaJobStore(db_path=os.path.join(tmpdir, "jobs.db"))
            mc = MediaController(job_store=store)
            fake_img = os.path.join(tmpdir, "bad.png")
            with open(fake_img, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 200)

            job = store.create_job("image_gen", "manga scene of a couple", session_id="s1")
            fail_report = FidelityReport(
                style_fidelity="PASS",
                subject_fidelity="FAIL",
                overall_prompt_fidelity="FAIL",
                critical_failures=["subject mismatch"],
                explanation="Returned unrelated photo of man and dog.",
            )
            fake_res = SimpleNamespace(
                success=True,
                file_path=fake_img,
                file_paths=[fake_img],
                seed=12345,
                error="",
            )
            with patch.object(mc, "list_installed_image_models", return_value=[("sdxl", "hassakuXLIllustrious_v2.safetensors")]), \
                 patch("services.media_controller.generate_image", return_value=fake_res), \
                 patch("services.media_controller.validate_image_fidelity", return_value=fail_report):
                res_job = mc.execute_job(job.job_id)

            self.assertEqual(res_job.stage, "FAILED")
            self.assertEqual(res_job.output_files, [])
            self.assertIn("subject mismatch", res_job.error)
            self.assertEqual(res_job.plan["fidelity_report"]["overall_prompt_fidelity"], "FAIL")

        # MainWindow contextual resolution & distinct retry job
        with patch("ui.main_window.WakeWordWorker") as mock_ww, \
             patch("ui.main_window.ProactiveReminderWorker") as mock_rw:
            mock_ww.return_value = MagicMock()
            mock_rw.return_value = MagicMock()
            win = MainWindow()
            try:
                win.controller.manager.history = [
                    {"role": "user", "content": "Generate a manga story about a knight and dragon"},
                    {"role": "assistant", "content": "Chapter 1..."},
                ]
                resolved, style = win._resolve_contextual_image_prompt("okay now generate the images for these")
                self.assertEqual(resolved, "Generate a manga story about a knight and dragon")
                self.assertEqual(style, "anime")

                old_job = win.media_controller.job_store.create_job(
                    "image_gen", "manga knight", session_id="s1", plan={"seed": 999}
                )
                with patch.object(win, "_launch_media_worker") as mock_launch:
                    win._retry_media_job(old_job.job_id)
                    self.assertTrue(mock_launch.called)
                    new_job_id = mock_launch.call_args.args[0]
                    self.assertNotEqual(new_job_id, old_job.job_id)
                    new_job = win.media_controller.job_store.create_job(
                        old_job.job_id
                    ) if False else win.media_controller.job_store.get_job(new_job_id)
                    self.assertEqual(new_job.user_request, "manga knight")
                    self.assertEqual(new_job.plan["seed"], -1)

                # Manga/panel intent classification & contextual resolution
                from services.media_controller import classify_media_intent
                m_intent = classify_media_intent("okay good now generate the manga panels for these settings")
                self.assertEqual(m_intent.intent, "image_gen")
                resolved_m, style_m = win._resolve_contextual_image_prompt(m_intent.prompt)
                self.assertEqual(resolved_m, "Generate a manga story about a knight and dragon")
                self.assertEqual(style_m, "anime")

                # Smart auto-scroll: when user scrolls up during typing, _update_typing must not snap back
                sb = win.scroll.verticalScrollBar()
                sb.setRange(0, 500)
                sb.setValue(100)
                win.full_text = "Hello world"
                win.current_text = ""
                win.current_index = 0
                b = ChatBubble("", False)
                win._update_typing(b)
                self._app.processEvents()
                self.assertEqual(sb.value(), 100)
            finally:
                win._exiting = True
                if getattr(win, "tray", None) is not None:
                    win.tray.hide()
                win.close()

    def test_live_rating_routes_to_web_search_and_appends_sources(self):
        from engine.intent_router import IntentRouter
        from engine.conversation_manager import ConversationManager

        d = IntentRouter.classify("whats the rating of the new harry potter series")
        self.assertTrue(d.requires_tool)
        self.assertIn("web_search", d.preferred_tools)

        cm = ConversationManager()
        fake_res = SimpleNamespace(
            response_text="ok",
            steps=[
                SimpleNamespace(
                    step=1,
                    tool_name="web_search",
                    arguments={"query": "new harry potter series rating"},
                    output="Results:\n1. IMDb (https://www.imdb.com/title/tt12345/): 8.1/10\n2. Rotten Tomatoes (https://www.rottentomatoes.com/tv/harry_potter): 81%",
                    approved=True,
                )
            ],
            used_tools=True,
        )
        with patch.object(cm.llm, "generate_response", return_value="HBO's Harry Potter series holds 8.1/10 on IMDb and 81% on Rotten Tomatoes."):
            out = cm._summarize_agent_result("whats the rating of the new harry potter series", fake_res)
        self.assertIn("[`↗ imdb.com`](https://www.imdb.com/title/tt12345/)", out)
        self.assertIn("[`↗ rottentomatoes.com`](https://www.rottentomatoes.com/tv/harry_potter)", out)
        self.assertNotIn("**Sources:**", out)

        from PyQt6.QtCore import Qt
        b = ChatBubble("", is_user=False)
        self.assertTrue(bool(b.label.textInteractionFlags() & Qt.TextInteractionFlag.LinksAccessibleByMouse))
        self.assertTrue(b.label.openExternalLinks())
        with patch.object(b, "_fetch_image") as mock_fetch:
            b.set_final_content("Here is a summary [`↗ Variety`](https://variety.com/a)\n\n![Image](https://example.com/pic.jpg)")
            self.assertNotIn("![Image]", b.label.text())
            self.assertEqual(len(b._image_labels), 1)
            mock_fetch.assert_called()

    def test_app_launch_routing_open_app_and_current_date_prompt(self):
        from datetime import datetime
        from engine.intent_router import IntentRouter
        from engine.tool_router import ToolRouter
        from engine.cognitive_engine import DeepLayer

        for phrase in ("Open browser.", "Play Spotify.", "Open Steam.", "Open WhatsApp."):
            d = IntentRouter.classify(phrase)
            self.assertTrue(d.requires_tool, f"{phrase} should require tool")

        d_rating = IntentRouter.classify("gimme avengers doomsday rating")
        self.assertTrue(d_rating.requires_tool)
        self.assertIn("web_search", d_rating.preferred_tools)

        tr = ToolRouter({"brave": r"C:\Fake\Brave.lnk"})
        with patch("os.startfile") as mock_start, \
             patch("subprocess.Popen", side_effect=FileNotFoundError):
            res_b = tr._open_app("browser")
            self.assertIn("Opening brave", res_b)
            mock_start.assert_called_with(r"C:\Fake\Brave.lnk")

            res_s = tr._open_app("spotify")
            self.assertIn("Opening spotify", res_s)
            mock_start.assert_called_with("spotify:")

        msgs = DeepLayer.build_messages("You are Luna.", "Be concise.", [], "hi")
        today_iso = datetime.now().strftime("%Y-%m-%d")
        self.assertIn(today_iso, msgs[0]["content"])

    def test_extract_first_grid_per_item_download_all_and_in_app_overlay(self):
        from PyQt6.QtWidgets import QDialog
        from ui.main_window import MainWindow

        ext_payload = {
            "platform": "Instagram",
            "title": "muskankaria",
            "resolved_url": "https://www.instagram.com/p/Dhc7B9lCPK9/",
            "output_dir": "",
            "items": [
                {"url": "https://example.com/1.jpg", "is_video": False, "thumb_url": "https://example.com/1.jpg", "index": 1},
                {"url": "https://example.com/2.mp4", "is_video": True, "thumb_url": "https://example.com/2_t.jpg", "index": 2},
            ],
        }
        with patch("ui.main_window.WakeWordWorker") as mock_ww, \
             patch("ui.main_window.ProactiveReminderWorker") as mock_rw, \
             patch.object(ChatBubble, "_fetch_image"):
            mock_ww.return_value = MagicMock()
            mock_rw.return_value = MagicMock()
            win = MainWindow()
            win.resize(1000, 700)
            win.show()
            try:
                win.add_message("Here is your requested post", False, model_meta={"extracted_media": ext_payload})
                bubble = win.chat_layout.itemAt(win.chat_layout.count() - 2).widget()
                self.assertIsInstance(bubble, ChatBubble)
                self.assertEqual(len(bubble._image_labels), 2)
                self.assertEqual(len(bubble._tile_dl_btns), 2)
                self.assertFalse(bubble.download_all_btn.isHidden())
                self.assertIn("Download All (2)", bubble.download_all_btn.text())

                # Clicking tile opens in-app overlay (same MainWindow, NOT a QDialog)
                with patch.object(win.media_overlay, "_fetch_bytes"):
                    bubble._open_image_lightbox(0)
                    self.assertTrue(win.media_overlay.isVisible())
                    self.assertIs(win.media_overlay.parentWidget(), win)
                    self.assertNotIsInstance(win.media_overlay, QDialog)
                    self.assertEqual(win.media_overlay.counter_lbl.text(), "1 / 2")
                    win.media_overlay.step(1)
                    self.assertEqual(win.media_overlay.counter_lbl.text(), "2 / 2")
                    win.media_overlay.close_overlay()
                    self.assertFalse(win.media_overlay.isVisible())
            finally:
                win._exiting = True
                if getattr(win, "tray", None) is not None:
                    win.tray.hide()
                win.close()


if __name__ == "__main__":
    unittest.main()
