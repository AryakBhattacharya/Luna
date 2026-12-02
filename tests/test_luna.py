import unittest

from engine.evolution_engine import EvolutionEngine
from engine.tool_router import ToolRouter
from engine.tool_schemas import TOOL_SCHEMAS
from engine.tools.timer_tool import TimerTool
from services.llm_client import LLMClient
from utils.memory_store import MemoryStore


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
        self.assertEqual(client._get_route(role="conversation")[0], "ollama")
        self.assertEqual(client._get_route(role="tool")[:2], ("gemini", "gemini-2.5-flash"))
        self.assertEqual(client._get_route(role="factual")[:2], ("gemini", "gemini-2.5-flash"))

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
        self.assertEqual(sessions[0]["title"], "hello world")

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


if __name__ == "__main__":
    unittest.main()
