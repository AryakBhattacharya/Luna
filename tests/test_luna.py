import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from engine.agent_loop import AgentLoop
from engine.conversation_manager import ConversationManager
from engine.evolution_engine import EvolutionEngine
from engine.profile_extractor import extract_profile_facts
from engine.tool_router import ToolRouter
from engine.tool_schemas import TOOL_SCHEMAS
from engine.tool_tiers import TIER_1, TIER_2, TIER_3, get_tool_tier
from engine.tools.timer_tool import TimerTool
from engine.tools.workspace_tools import WorkspaceTools
from services import google_auth
from services.llm_client import LLMClient
from utils.memory_store import MemoryStore


class _DummyCreds:
    valid = True
    expired = False
    refresh_token = "dummy_refresh"


class TestLunaCore(unittest.TestCase):
    def test_tool_schemas_unique(self):
        names = [t["function"]["name"] for t in TOOL_SCHEMAS]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("analyze_screen", names)
        self.assertIn("media_control", names)
        self.assertIn("daily_briefing", names)
        self.assertIn("gmail_list_emails", names)
        self.assertIn("tasks_list", names)

    def test_llm_routing_roles(self):
        client = LLMClient()
        self.assertEqual(client._get_route(role="conversation")[0], "magnitude")
        self.assertEqual(client._get_route(role="tool")[:2], ("gemini", "gemini-3.1-flash-lite"))
        self.assertEqual(client._get_route(role="factual")[:2], ("gemini", "gemini-3.1-flash-lite"))

        # Pin unified model across all roles
        client.set_active_model("gemini", "gemini-3.1-flash-lite")
        self.assertEqual(client._get_route(role="conversation")[:2], ("gemini", "gemini-3.1-flash-lite"))
        self.assertEqual(client._get_route(role="tool")[:2], ("gemini", "gemini-3.1-flash-lite"))
        self.assertEqual(client._get_route(role="factual")[:2], ("gemini", "gemini-3.1-flash-lite"))

        # Clear override restores split-brain
        client.set_active_model(None, None)
        self.assertEqual(client._get_route(role="conversation")[0], "magnitude")

    def test_preflight_memory_fallback(self):
        from unittest.mock import patch

        client = LLMClient()
        heavy = client.default_model
        light = client.low_resource_model

        with patch.object(client, "_is_magnitude_worker_loaded", return_value=False):
            # Plenty of RAM & VRAM -> heavy first, light second, cloud third
            with patch.object(client, "_get_available_memory_mb", return_value=(8000.0, 7500.0)):
                cands = client._resolve_candidates("magnitude", heavy, "gemini", "gemini-3.1-flash-lite")
                self.assertEqual(cands, [("magnitude", heavy), ("magnitude", light), ("gemini", "gemini-3.1-flash-lite")])

            # Low RAM/VRAM for 35B, enough for 9B -> switches to 9B first, cloud fallback
            with patch.object(client, "_get_available_memory_mb", return_value=(2200.0, 5500.0)):
                cands = client._resolve_candidates("magnitude", heavy, "gemini", "gemini-3.1-flash-lite")
                self.assertEqual(cands, [("magnitude", light), ("gemini", "gemini-3.1-flash-lite")])

            # Critically low RAM/VRAM -> fast fallback directly to Gemini
            with patch.object(client, "_get_available_memory_mb", return_value=(800.0, 2000.0)):
                cands = client._resolve_candidates("magnitude", heavy, "gemini", "gemini-3.1-flash-lite")
                self.assertEqual(cands, [("gemini", "gemini-3.1-flash-lite")])

    def test_per_session_model_selection(self):
        cm = ConversationManager()
        cm.memory_store = MemoryStore(":memory:")
        s1 = cm.new_chat()
        cm.set_session_model("gemini", "gemini-3.1-flash-lite")
        self.assertEqual(cm.llm.get_active_model(), ("gemini", "gemini-3.1-flash-lite"))

        s2 = cm.new_chat()
        self.assertIsNone(cm.llm.get_active_model())
        cm.set_session_model("magnitude", "hf:mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF/Huihui-Qwen3.5-35B-A3B-abliterated.Q4_K_M.gguf")
        self.assertEqual(
            cm.llm.get_active_model(),
            ("magnitude", "hf:mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF/Huihui-Qwen3.5-35B-A3B-abliterated.Q4_K_M.gguf"),
        )

        cm.load_session(s1)
        self.assertEqual(cm.llm.get_active_model(), ("gemini", "gemini-3.1-flash-lite"))
        cm.load_session(s2)
        self.assertEqual(
            cm.llm.get_active_model(),
            ("magnitude", "hf:mradermacher/Huihui-Qwen3.5-35B-A3B-abliterated-GGUF/Huihui-Qwen3.5-35B-A3B-abliterated.Q4_K_M.gguf"),
        )

    def test_reasoning_effort_override(self):
        client = LLMClient()
        default_mod = client.default_model
        self.assertEqual(client._model_params(default_mod).get("reasoning_effort"), "none")
        client.set_reasoning_effort("high")
        self.assertEqual(client._model_params(default_mod).get("reasoning_effort"), "high")
        client.set_reasoning_effort("none")
        self.assertEqual(client._model_params(default_mod).get("reasoning_effort"), "none")

    def test_memory_store(self):
        store = MemoryStore(":memory:")
        sid = store.create_session("New Chat")
        store.add_message("user", "hello world", session_id=sid)
        store.add_message("assistant", "hi there", session_id=sid)
        msgs = store.get_session_messages(sid, limit=5)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["content"], "hello world")

        sessions = store.list_sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["title"], "Hello World")

        store.delete_session(sid)
        self.assertEqual(len(store.list_sessions()), 0)

        store.set_fact("Editor", "VS Code")
        self.assertEqual(store.get_all_facts()["editor"], "VS Code")

    def test_evolution_engine_bounds(self):
        engine = EvolutionEngine()
        state = {
            "dominance_level": 0.4,
            "trust_level": 0.65,
            "directive_success_rate": 0.7,
            "recent_resistance_level": 0.2,
            "proactivity_enabled": False,
        }
        event = {
            "directive_given": True,
            "action_completed": True,
            "user_resistance_level": 0.1,
            "insight_given": True,
            "insight_acknowledged": True,
            "misjudgment_occurred": False,
        }
        engine.process_event(event, state)
        self.assertTrue(0.0 <= state["dominance_level"] <= 1.0)
        self.assertTrue(0.0 <= state["trust_level"] <= 1.0)
        self.assertTrue(state["proactivity_enabled"])

    def test_tool_router_memory_and_timer(self):
        store = MemoryStore(":memory:")
        router = ToolRouter(app_index={}, memory_store=store)
        res = router.execute_tool_call("remember_fact", {"key": "city", "value": "Kolkata"})
        self.assertIn("Remembered", res)
        self.assertEqual(store.get_all_facts()["city"], "Kolkata")

        timer_res = router.execute_tool_call("set_timer", {"seconds": 30, "label": "Tea"})
        self.assertIn("Started Tea", timer_res)
        cancel_res = TimerTool.cancel_all()
        self.assertIn("Cancelled 1", cancel_res)

    def test_user_profile_crud_and_prompt_injection(self):
        store = MemoryStore(":memory:")
        store.update_profile({
            "name": "Arya Kumar",
            "nickname": "Arya",
            "email": "arya@example.com",
            "role": "AI Engineer",
            "response_style": "Direct and concise",
            "goals": "Build autonomous Luna",
            "working_hours": "9am-6pm IST",
            "custom_instructions": "Avoid fluff.",
        })
        store.set_fact("editor", "VS Code", category="preference", source="manual")
        store.set_fact("editor", "Cursor", category="preference", source="auto")

        profile = store.get_profile()
        self.assertEqual(profile["name"], "Arya Kumar")
        self.assertEqual(profile["nickname"], "Arya")
        self.assertEqual(profile["email"], "arya@example.com")
        self.assertEqual(profile["custom_instructions"], "Avoid fluff.")

        facts = store.get_facts_detailed()
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["value"], "Cursor")

        summary = store.get_profile_summary()
        self.assertIn("Arya Kumar", summary)
        self.assertIn("Nickname: Arya", summary)
        self.assertIn("Email: arya@example.com", summary)
        self.assertIn("Direct and concise", summary)
        self.assertIn("editor=Cursor", summary)

        store.delete_fact("editor")
        self.assertEqual(store.get_all_facts(), {})

        # Verify prompt injection in ConversationManager
        cm = ConversationManager()
        cm.memory_store = store
        conv_prompt = cm._build_conversation_prompt()
        tool_prompt = cm._build_tool_router_prompt()
        self.assertIn("Arya", conv_prompt)
        self.assertIn("Arya", tool_prompt)

    def test_profile_fact_extractor_deduplicates(self):
        store = MemoryStore(":memory:")
        store.set_fact("city", "Delhi", category="identity", source="auto")
        mock_llm = MagicMock()
        mock_llm.generate_response.return_value = '[{"key": "city", "value": "Kolkata", "category": "identity"}]'
        saved = extract_profile_facts(mock_llm, store, "I live in Kolkata now.", "Got it.")
        self.assertEqual(len(saved), 1)
        self.assertEqual(store.get_all_facts()["city"], "Kolkata")

    def test_agent_loop_multistep_and_error_recovery(self):
        store = MemoryStore(":memory:")
        router = ToolRouter(app_index={}, memory_store=store)
        mock_llm = MagicMock()
        # Step 1: try reading missing file -> error observation; Step 2: remember_fact -> Step 3: done
        mock_llm.detect_tool_calls.side_effect = [
            [{"name": "file_read", "arguments": {"path": "nonexistent_luna_test_file.txt"}}],
            [{"name": "remember_fact", "arguments": {"key": "recovery", "value": "ok"}}],
            [],
        ]
        steps_seen = []
        loop = AgentLoop(mock_llm, router, max_steps=5)
        res = loop.run("Check file and note recovery", "system", on_step=steps_seen.append)

        self.assertTrue(res.used_tools)
        self.assertTrue(res.had_errors)
        self.assertFalse(res.hit_max_steps)
        self.assertEqual(len(res.steps), 2)
        self.assertEqual(store.get_all_facts()["recovery"], "ok")
        self.assertTrue(any("Step 1/5" in s for s in steps_seen))

    def test_agent_loop_max_steps_termination(self):
        router = ToolRouter(app_index={})
        mock_llm = MagicMock()
        mock_llm.detect_tool_calls.side_effect = [
            [{"name": "get_system_info", "arguments": {}}],
            [{"name": "file_list", "arguments": {"directory": "."}}],
            [{"name": "remember_fact", "arguments": {"key": "k", "value": "v"}}],
        ]
        loop = AgentLoop(mock_llm, router, max_steps=2)
        res = loop.run("Do many things", "system")
        self.assertTrue(res.hit_max_steps)
        self.assertEqual(len(res.steps), 2)

    def test_tier_3_approval_gating(self):
        self.assertEqual(get_tool_tier("web_search"), TIER_1)
        self.assertEqual(get_tool_tier("file_write"), TIER_2)
        self.assertEqual(get_tool_tier("gmail_send_email"), TIER_3)
        self.assertEqual(get_tool_tier("file_delete"), TIER_3)
        self.assertEqual(get_tool_tier("system_power"), TIER_3)

        router = MagicMock()
        mock_llm = MagicMock()
        mock_llm.detect_tool_calls.side_effect = [
            [{"name": "gmail_send_email", "arguments": {"to": "a@b.com", "subject": "Hi", "body": "Test"}}],
            [],
        ]
        loop = AgentLoop(mock_llm, router, max_steps=3)
        res = loop.run("Send email to a@b.com", "system", approval_callback=lambda *_: False)
        router.execute_tool_call.assert_not_called()
        self.assertFalse(res.steps[0].approved)
        self.assertIn("denied", res.steps[0].output.lower())

        # Also ensure Tier 3 never runs when approval_callback is None
        mock_llm.detect_tool_calls.side_effect = [
            [{"name": "file_delete", "arguments": {"path": "important.txt"}}],
            [],
        ]
        res2 = loop.run("Delete important.txt", "system", approval_callback=None)
        router.execute_tool_call.assert_not_called()
        self.assertFalse(res2.steps[0].approved)

    def test_google_auth_states_mocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_p = os.path.join(tmp, "token.pickle")
            creds_p = os.path.join(tmp, "credentials.json")
            acct_p = os.path.join(tmp, "google_account.json")

            with patch.object(google_auth, "TOKEN_PATH", token_p), \
                 patch.object(google_auth, "CREDENTIALS_PATH", creds_p), \
                 patch.object(google_auth, "ACCOUNT_CACHE_PATH", acct_p):
                google_auth._cached_creds = None
                status = google_auth.get_auth_status()
                self.assertFalse(status["connected"])
                self.assertIn("missing", status["error"].lower())

                with open(creds_p, "w", encoding="utf-8") as f:
                    f.write('{"installed": {"client_id": "x"}}')

                fake_creds = _DummyCreds()
                fake_flow = MagicMock()
                fake_flow.run_local_server.return_value = fake_creds

                with patch("services.google_auth.InstalledAppFlow.from_client_secrets_file", return_value=fake_flow), \
                     patch("services.google_auth._fetch_account_info", return_value={"email": "luna@example.com", "name": "Luna User", "given_name": "Luna"}):
                    signed_in = google_auth.sign_in_interactive()
                    self.assertTrue(signed_in["connected"])
                    self.assertEqual(signed_in["email"], "luna@example.com")
                    self.assertEqual(signed_in["name"], "Luna User")
                    self.assertTrue(os.path.exists(token_p))

                    store = MemoryStore(":memory:")
                    synced = google_auth.sync_google_profile_to_memory(store, status=signed_in, overwrite=True)
                    self.assertEqual(synced["name"], "Luna User")
                    self.assertEqual(synced["email"], "luna@example.com")
                    self.assertEqual(synced["nickname"], "Luna")

                signed_out = google_auth.sign_out()
                self.assertFalse(signed_out["connected"])
                self.assertFalse(os.path.exists(token_p))

    def test_workspace_tools_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            f_path = os.path.join(tmp, "note.txt")
            w_res = WorkspaceTools.file_write(f_path, "hello luna")
            self.assertIn("Wrote", w_res)
            r_res = WorkspaceTools.file_read(f_path)
            self.assertIn("hello luna", r_res)
            l_res = WorkspaceTools.file_list(tmp)
            self.assertIn("note.txt", l_res)
            o_res = WorkspaceTools.file_organize(tmp)
            self.assertIn("Documents/note.txt", o_res)
            d_res = WorkspaceTools.file_delete(os.path.join(tmp, "Documents", "note.txt"))
            self.assertIn("Deleted", d_res)

            with self.assertRaises(PermissionError):
                WorkspaceTools.file_read(r"C:\Windows\System32\drivers\etc\hosts")

            sh_res = WorkspaceTools.run_shell("echo luna_ok", working_dir=tmp)
            self.assertIn("Exit code: 0", sh_res)
            self.assertIn("luna_ok", sh_res)

    def test_linked_directories_persistence_and_prompt(self):
        store = MemoryStore(":memory:")
        with tempfile.TemporaryDirectory() as tmp:
            store.add_linked_directory(tmp, label="Work")
            dirs = store.get_linked_directories()
            self.assertEqual(len(dirs), 1)
            self.assertEqual(dirs[0]["label"], "Work")
            self.assertIn("Work:", store.get_linked_directories_summary())

            cm = ConversationManager()
            cm.memory_store = store
            cm.set_active_workspace(tmp)
            self.assertIn("Linked Directories:", cm._build_tool_router_prompt())
            self.assertIn("Active Project Workspace:", cm._build_tool_router_prompt())

            # Relative path should resolve inside active workspace
            WorkspaceTools.file_write("ws_test.txt", "scoped")
            self.assertTrue(os.path.exists(os.path.join(tmp, "ws_test.txt")))
            cm.set_active_workspace("")

            store.remove_linked_directory(tmp)
            self.assertEqual(store.get_linked_directories(), [])


if __name__ == "__main__":
    unittest.main()
