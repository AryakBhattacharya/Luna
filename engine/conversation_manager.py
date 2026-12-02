import json
import re
from datetime import datetime

from services.llm_client import LLMClient
from engine.evolution_engine import EvolutionEngine
from engine.pattern_interpreter import PatternInterpreter
from engine.tool_router import ToolRouter
from engine.tool_schemas import TOOL_SCHEMAS
from utils.app_indexer import AppIndexer
from utils.event_logger import EventLogger
from utils.memory_store import MemoryStore
from utils.pattern_memory import PatternMemory
from utils.state_manager import StateManager


class ConversationManager:
    """
    Orchestrates Luna's behavior:
    1. Routes actionable requests via LLM tool calling (fast tool model).
    2. Handles open conversation via the uncensored local persona model.
    3. Persists conversation history, user facts, and evolution state.
    """

    def __init__(self):
        self.state = StateManager.load_state()
        self.llm = LLMClient()
        self.evolution_engine = EvolutionEngine()

        self.app_index = AppIndexer.build_index()
        self.memory_store = MemoryStore()
        self.tool_router = ToolRouter(
            self.app_index,
            memory_store=self.memory_store,
            llm_client=self.llm,
        )

        self.pattern_memory = PatternMemory.load()
        self.event_logger = EventLogger()
        self.current_session_id = self.memory_store.create_session("New Chat")
        self.history = []

        self.last_event = None
        self.last_response = None

    def new_chat(self) -> str:
        self.current_session_id = self.memory_store.create_session("New Chat")
        self.history = []
        return self.current_session_id

    def load_session(self, session_id: str) -> list:
        self.current_session_id = session_id
        self.history = self.memory_store.get_session_messages(session_id, limit=50)
        return self.history

    def list_sessions(self) -> list:
        return self.memory_store.list_sessions()

    def delete_session(self, session_id: str):
        self.memory_store.delete_session(session_id)
        if session_id == self.current_session_id:
            self.new_chat()

    # =========================================
    # Pattern Memory & Event Recording
    # =========================================

    def _update_pattern_memory(self, event):
        memory = self.pattern_memory
        memory["conversation_count"] = memory.get("conversation_count", 0) + 1

        if event.get("friction_type") == "avoidance":
            memory["avoidance_patterns"] = memory.get("avoidance_patterns", 0) + 1

        if event.get("directive_given") and event.get("action_completed"):
            memory["directive_follow_through"] = memory.get("directive_follow_through", 0) + 1

        if event.get("insight_given") and event.get("insight_acknowledged"):
            memory["insight_acceptance"] = memory.get("insight_acceptance", 0) + 1

        PatternMemory.save(memory)
        self.pattern_memory = memory

    def _record_interaction(self, user_input: str, response_text: str, interaction_type: str):
        event = self._build_interaction_event(
            user_input=user_input,
            response_text=response_text,
            interaction_type=interaction_type,
        )
        self.event_logger.log_event(event)
        self.evolution_engine.process_event(event, self.state)
        self._update_pattern_memory(event)
        StateManager.save_state(self.state)
        self.last_event = event

    # =========================================
    # PUBLIC ENTRY POINT
    # =========================================

    def handle_user_input(self, user_input: str):
        now_str = datetime.now().astimezone().isoformat()
        from utils.location import get_current_location
        loc = get_current_location()
        loc_str = f"{loc.get('city', '')}, {loc.get('region', '')}, {loc.get('country', '')}".strip(", ")
        router_messages = [
            {
                "role": "system",
                "content": (
                    "You are Luna's tool router. Current local datetime: "
                    f"{now_str}. "
                    + (f"User location: {loc_str}. " if loc_str else "")
                    + "Use recent conversation context to resolve follow-ups. "
                    "Call tools ONLY when clearly requested (desktop control, timers, "
                    "live web/weather search, files, memory, Calendar, Drive, Gmail, Tasks). "
                    "NEVER call system_power for greetings or goodbyes like 'bye'. "
                    "NEVER call remember_fact on gibberish."
                ),
            },
        ]
        router_messages.extend(self.history[-4:])
        router_messages.append({"role": "user", "content": user_input})

        tool_calls = self.llm.detect_tool_calls(router_messages, TOOL_SCHEMAS)

        if tool_calls:
            results = self.tool_router.execute_many(tool_calls)
            raw_result = "\n".join(results) if len(results) > 1 else results[0]

            # Summarize web_search / daily_briefing tool outputs cleanly via Gemini factual route
            if any(c.get("name") in ("web_search", "daily_briefing") for c in tool_calls):
                response_text = self.llm.generate_response(
                    [
                        {
                            "role": "system",
                            "content": (
                                "You are Luna. Answer the user's question accurately and concisely "
                                "(2-3 sentences max) using the live search data below. "
                                "Ignore any ads or stock-photo boilerplate."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Question: {user_input}\n\nSearch data:\n{raw_result}",
                        },
                    ],
                    user_input=user_input,
                    role="factual",
                )
            else:
                response_text = raw_result

            self.history.append({"role": "user", "content": user_input})
            self.history.append({"role": "assistant", "content": response_text})
            self.memory_store.add_message("user", user_input, session_id=self.current_session_id)
            self.memory_store.add_message("assistant", response_text, session_id=self.current_session_id)
            self._record_interaction(user_input, response_text, "tool_execution")
        else:
            response_text = self._handle_conversation_mode(user_input)

        self.last_response = response_text
        return response_text

    def handle_user_input_stream(self, user_input: str, on_chunk=None):
        """
        Streaming variant of handle_user_input(): executes tools immediately if
        detected, or streams conversation tokens via on_chunk(delta) for low-latency TTS.
        """
        now_str = datetime.now().astimezone().isoformat()
        from utils.location import get_current_location
        loc = get_current_location()
        loc_str = f"{loc.get('city', '')}, {loc.get('region', '')}, {loc.get('country', '')}".strip(", ")
        router_messages = [
            {
                "role": "system",
                "content": (
                    "You are Luna's tool router. Current local datetime: "
                    f"{now_str}. "
                    + (f"User location: {loc_str}. " if loc_str else "")
                    + "Use recent conversation context to resolve follow-ups. "
                    "Call tools ONLY when clearly requested (desktop control, timers, "
                    "live web/weather search, files, memory, Calendar, Drive, Gmail, Tasks). "
                    "NEVER call system_power for greetings or goodbyes like 'bye'. "
                    "NEVER call remember_fact on gibberish."
                ),
            },
        ]
        router_messages.extend(self.history[-4:])
        router_messages.append({"role": "user", "content": user_input})

        tool_calls = self.llm.detect_tool_calls(router_messages, TOOL_SCHEMAS)

        if tool_calls:
            results = self.tool_router.execute_many(tool_calls)
            raw_result = "\n".join(results) if len(results) > 1 else results[0]
            if any(c.get("name") in ("web_search", "daily_briefing") for c in tool_calls):
                response_text = self.llm.generate_response(
                    [
                        {
                            "role": "system",
                            "content": (
                                "You are Luna. Answer accurately and concisely (2-3 sentences max) "
                                "using the live data below."
                            ),
                        },
                        {"role": "user", "content": f"Question: {user_input}\n\nData:\n{raw_result}"},
                    ],
                    user_input=user_input,
                    role="factual",
                )
            else:
                response_text = raw_result
            if on_chunk:
                on_chunk(response_text)
            self.history.append({"role": "user", "content": user_input})
            self.history.append({"role": "assistant", "content": response_text})
            self.memory_store.add_message("user", user_input, session_id=self.current_session_id)
            self.memory_store.add_message("assistant", response_text, session_id=self.current_session_id)
            self._record_interaction(user_input, response_text, "tool_execution")
            self.last_response = response_text
            return response_text

        system_prompt = self._build_conversation_prompt()
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self.history[-6:])
        messages.append({"role": "user", "content": user_input})

        chunks = []
        for delta in self.llm.generate_response_stream(messages, user_input=user_input, tool_mode=False):
            chunks.append(delta)
            if on_chunk:
                on_chunk(delta)

        response_text = "".join(chunks).strip()
        self.history.append({"role": "user", "content": user_input})
        self.history.append({"role": "assistant", "content": response_text})
        self.memory_store.add_message("user", user_input, session_id=self.current_session_id)
        self.memory_store.add_message("assistant", response_text, session_id=self.current_session_id)
        self._record_interaction(user_input, response_text, "conversation")
        self.last_response = response_text
        return response_text

    # =========================================
    # CONVERSATION MODE (UNCENSORED MODEL)
    # =========================================

    def _handle_conversation_mode(self, user_input: str):
        system_prompt = self._build_conversation_prompt()

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self.history[-8:])
        messages.append({"role": "user", "content": user_input})

        response_text = self.llm.generate_response(
            messages,
            user_input=user_input,
            tool_mode=False,
        )

        self.history.append({"role": "user", "content": user_input})
        self.history.append({"role": "assistant", "content": response_text})
        self.memory_store.add_message("user", user_input, session_id=self.current_session_id)
        self.memory_store.add_message("assistant", response_text, session_id=self.current_session_id)

        self._record_interaction(user_input, response_text, "conversation")

        return response_text

    # =========================================
    # SYSTEM PROMPT BUILDER
    # =========================================

    def _build_conversation_prompt(self):
        core_identity = self._load_file("core/persona/core_identity.txt")

        state = self.state
        dominance = state.get("dominance_level", 0.4)
        resistance = state.get("recent_resistance_level", 0.2)
        trust = state.get("trust_level", 0.5)
        proactive = state.get("proactivity_enabled", False)

        insights = PatternInterpreter.interpret(self.pattern_memory)
        insight_context = "Insights: " + "; ".join(insights)

        from utils.location import get_current_location
        loc = get_current_location()
        loc_str = f"{loc.get('city', '')}, {loc.get('region', '')}, {loc.get('country', '')}".strip(", ")
        location_context = f"User Location: {loc_str}" if loc_str else ""

        facts = self.memory_store.get_all_facts()
        facts_context = (
            "Remembered Facts: " + ", ".join(f"{k}={v}" for k, v in facts.items())
            if facts
            else ""
        )

        return (
            f"{core_identity}\n\n"
            "Response Calibration:\n"
            f"- dominance={dominance}, resistance={resistance}, trust={trust}, proactivity={proactive}\n"
            "- Keep replies concise (1-3 sentences for voice), natural, and in-character.\n"
            "- Never use generic customer-service phrasing.\n"
            f"{insight_context}\n"
            f"{location_context}\n"
            f"{facts_context}"
        ).strip()

    def _load_file(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    # =========================================
    # EVENT BUILDER
    # =========================================

    def _build_interaction_event(self, user_input, response_text, interaction_type):
        lower_user = user_input.lower()
        lower_response = response_text.lower()

        directive_patterns = [
            r"^(start|go|try|do|take)\b",
            r"\bnow\b",
            r"\bspend \d+ minutes\b",
            r"\bfocus on\b",
        ]

        directive_given = False
        sentences = re.split(r"[.!?]\s*", lower_response.strip())
        for sentence in sentences:
            sentence = sentence.strip()
            for pattern in directive_patterns:
                if re.search(pattern, sentence):
                    directive_given = True
                    break
            if directive_given:
                break

        dominance = self.state.get("dominance_level", 0.4)
        if directive_given:
            if dominance > 0.75:
                directive_strength = "firm"
            elif dominance > 0.5:
                directive_strength = "moderate"
            else:
                directive_strength = "soft"
        else:
            directive_strength = "none"

        completion_phrases = ["done", "finished", "completed", "i did it", "it's done"]
        action_completed = False
        if self.last_event and self.last_event.get("directive_given"):
            for phrase in completion_phrases:
                if phrase in lower_user:
                    action_completed = True
                    break

        return {
            "timestamp": datetime.utcnow().isoformat(),
            "interaction_type": interaction_type,
            "task_context": "uncategorized",
            "emotional_signal_detected": "stable",
            "friction_type": "none",
            "directive_given": directive_given,
            "directive_strength": directive_strength,
            "action_completed": action_completed,
            "completion_latency_seconds": 0,
            "user_resistance_level": 0.2,
            "insight_given": False,
            "insight_acknowledged": False,
            "misjudgment_occurred": False,
        }
