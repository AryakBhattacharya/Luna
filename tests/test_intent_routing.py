import time
import unittest
from unittest.mock import MagicMock, patch

from engine.conversation_manager import ConversationManager
from engine.intent_router import (
    INTENT_CODING_DEBUGGING,
    INTENT_COMPLEX_REASONING,
    INTENT_CONTEXTUAL_FOLLOWUP,
    INTENT_EXTERNAL_RETRIEVAL,
    INTENT_FACTUAL_VERIFICATION,
    INTENT_NORMAL_CONVERSATION,
    INTENT_TOOL_EXECUTION,
    INTENT_WEB_SEARCH,
    IntentRouter,
)
from utils.memory_store import MemoryStore


class _FakeChoiceMsg:
    def __init__(self, content="Local Qwen reply", tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _FakeResponse:
    def __init__(self, content="Local Qwen reply", tool_calls=None):
        self.choices = [MagicMock(message=_FakeChoiceMsg(content, tool_calls))]


class TestIntentFirstRouting(unittest.TestCase):
    def _make_manager(self):
        cm = ConversationManager()
        cm.memory_store = MemoryStore(":memory:")
        cm.incognito = True
        cm.history = []
        return cm

    def test_intent_classifications(self):
        self.assertEqual(IntentRouter.classify("Hey Luna, how are you?").intent, INTENT_NORMAL_CONVERSATION)
        self.assertEqual(
            IntentRouter.classify("Why?", history=[{"role": "user", "content": "hi"}]).intent,
            INTENT_CONTEXTUAL_FOLLOWUP,
        )
        self.assertEqual(
            IntentRouter.classify("Write a Python function to reverse a linked list").intent,
            INTENT_CODING_DEBUGGING,
        )
        self.assertEqual(
            IntentRouter.classify("Compare microservices vs monolith architecture trade-offs").intent,
            INTENT_COMPLEX_REASONING,
        )
        self.assertEqual(
            IntentRouter.classify("Check my unread emails in Gmail").intent,
            INTENT_EXTERNAL_RETRIEVAL,
        )
        self.assertEqual(
            IntentRouter.classify("Search the web for Python 3.13 release notes").intent,
            INTENT_WEB_SEARCH,
        )
        self.assertEqual(
            IntentRouter.classify("Set a timer for 5 minutes").intent,
            INTENT_TOOL_EXECUTION,
        )
        self.assertEqual(
            IntentRouter.classify("Verify if Python 3.14 has been released").intent,
            INTENT_FACTUAL_VERIFICATION,
        )

    def test_scenario_1_to_4_local_direct_zero_cloud_calls(self):
        cm = self._make_manager()
        mock_client = MagicMock()

        def _fake_create(**kwargs):
            time.sleep(0.002)
            return _FakeResponse("Here is a direct local response.")

        mock_client.chat.completions.create.side_effect = _fake_create
        cm.llm._clients["magnitude"] = mock_client
        cm.llm._clients["gemini"] = MagicMock()

        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=True), \
             patch.object(cm.llm, "_is_magnitude_worker_loaded", return_value=True), \
             patch.object(cm.llm, "_get_available_memory_mb", return_value=(8000.0, 6000.0)):

            # 1. Simple conversational message
            r1 = cm.handle_user_input("Hey Luna, good morning!")
            self.assertEqual(r1, "Here is a direct local response.")
            self.assertEqual(cm.last_metrics["intent"], INTENT_NORMAL_CONVERSATION)
            self.assertEqual(cm.last_metrics["external_llm_calls"], 0)
            self.assertEqual(cm.last_metrics["local_llm_calls"], 1)
            self.assertLess(cm.last_metrics["classification_latency_ms"], 10.0)

            # 2. Multi-turn follow-up
            r2 = cm.handle_user_input("Tell me more")
            self.assertEqual(cm.last_metrics["intent"], INTENT_CONTEXTUAL_FOLLOWUP)
            self.assertEqual(cm.last_metrics["external_llm_calls"], 0)
            self.assertEqual(cm.last_metrics["local_llm_calls"], 1)

            # 3. Complex reasoning
            r3 = cm.handle_user_input("Compare event-driven vs request-response architecture trade-offs")
            self.assertEqual(cm.last_metrics["intent"], INTENT_COMPLEX_REASONING)
            self.assertEqual(cm.last_metrics["external_llm_calls"], 0)
            self.assertEqual(cm.last_metrics["local_llm_calls"], 1)

            # 4. Coding request
            r4 = cm.handle_user_input("Why am I getting TypeError in my Python function?")
            self.assertEqual(cm.last_metrics["intent"], INTENT_CODING_DEBUGGING)
            self.assertEqual(cm.last_metrics["external_llm_calls"], 0)
            self.assertEqual(cm.last_metrics["local_llm_calls"], 1)

            # Gemini client was never called at all
            cm.llm._clients["gemini"].chat.completions.create.assert_not_called()

    def test_scenario_5_6_8_10_tools_and_post_tool_followup(self):
        cm = self._make_manager()
        cm.llm.detect_tool_calls = MagicMock(
            side_effect=[
                [{"name": "web_search", "arguments": {"query": "Python 3.13 release"}}],
                [],
                [{"name": "set_timer", "arguments": {"seconds": 10, "label": "Tea"}}],
                [],
                [{"name": "web_search", "arguments": {"query": "is Pluto a dwarf planet"}}],
                [],
            ]
        )
        cm.llm.generate_response = MagicMock(return_value="Synthesized on conversational model.")

        # 5. Explicit web search
        with patch.object(cm.tool_router, "execute_tool_call", return_value="Python 3.13 released Oct 2024."):
            res_search = cm.handle_user_input("Search the web for Python 3.13 release")
            self.assertEqual(res_search, "Synthesized on conversational model.")
            # Synthesis must pass role=None (conversational model), not role="factual"
            _, kwargs = cm.llm.generate_response.call_args
            self.assertIsNone(kwargs.get("role"))

        # 6. Explicit tool execution (instant tool returns directly without extra LLM synthesis)
        res_timer = cm.handle_user_input("Set a timer for 10 seconds")
        self.assertIn("Started Tea", res_timer)
        from engine.tools.timer_tool import TimerTool
        TimerTool.cancel_all()

        # 8. Explicit factual verification
        with patch.object(cm.tool_router, "execute_tool_call", return_value="Yes, Pluto is a dwarf planet."):
            res_verify = cm.handle_user_input("Verify whether Pluto is a dwarf planet")
            self.assertEqual(res_verify, "Synthesized on conversational model.")

        # 10. Continuing a conversation after a tool invocation should NOT trigger tool_router
        cm.llm.detect_tool_calls.reset_mock()
        res_followup = cm.handle_user_input("Thanks, that makes sense!")
        cm.llm.detect_tool_calls.assert_not_called()
        self.assertEqual(res_followup, "Synthesized on conversational model.")

    def test_scenario_7_ambiguous_factual_question(self):
        cm = self._make_manager()
        cm.llm.detect_tool_calls = MagicMock()
        cm.llm.generate_response = MagicMock(return_value="Could you clarify what you're referring to?")

        res = cm.handle_user_input("What about those things?")
        cm.llm.detect_tool_calls.assert_not_called()
        self.assertIn("clarify", res.lower())

    def test_scenario_9_manual_model_selection_preserves_qwen(self):
        cm = self._make_manager()
        qwen_id = cm.llm.default_model
        cm.set_session_model("magnitude", qwen_id)

        mock_mag = MagicMock()
        mock_mag.chat.completions.create.return_value = _FakeResponse("Qwen 9B manual response.")
        mock_gem = MagicMock()
        cm.llm._clients["magnitude"] = mock_mag
        cm.llm._clients["gemini"] = mock_gem

        with patch("services.magnitude_lifecycle.is_magnitude_running", return_value=True), \
             patch.object(cm.llm, "_is_magnitude_worker_loaded", return_value=True), \
             patch.object(cm.llm, "_get_available_memory_mb", return_value=(8000.0, 6000.0)):
            res = cm.handle_user_input("Explain how a hash table works.")
            self.assertEqual(res, "Qwen 9B manual response.")
            mock_mag.chat.completions.create.assert_called_once()
            mock_gem.chat.completions.create.assert_not_called()
            self.assertEqual(cm.llm.get_active_model(), ("magnitude", qwen_id))

            # Switch to Gemini manually and verify
            cm.set_session_model("gemini", "gemini-3.1-flash-lite")
            mock_gem.chat.completions.create.return_value = _FakeResponse("Gemini manual response.")
            res2 = cm.handle_user_input("Tell me a joke.")
            self.assertEqual(res2, "Gemini manual response.")
            self.assertEqual(cm.llm.get_active_model(), ("gemini", "gemini-3.1-flash-lite"))


if __name__ == "__main__":
    unittest.main()
