import json
import re
import threading
import time
from datetime import datetime

from services.llm_client import LLMClient
from engine.agent_loop import AgentLoop, INSTANT_TOOLS
from engine.cognitive_engine import (
    DeepLayer,
    ReflectionLayer,
    SpeechSegment,
    SurfaceLayer,
    parse_speech_segments,
)
from engine.context_filter import ContextRelevanceFilter
from engine.dynamic_state import DynamicStateManager
from engine.evolution_engine import EvolutionEngine
from engine.intent_router import IntentDecision, IntentRouter
from engine.pattern_interpreter import PatternInterpreter
from engine.proactivity_manager import CompanionProactivityManager
from engine.profile_extractor import extract_profile_facts
from engine.tool_router import ToolRouter
from engine.tool_schemas import TOOL_SCHEMAS
from engine.tools.workspace_tools import set_active_workspace as set_tool_workspace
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
        self.dynamic_state_manager = DynamicStateManager()
        self.surface_layer = SurfaceLayer()
        self.deep_layer = DeepLayer()
        self.reflection_layer = ReflectionLayer()
        self.proactivity_manager = CompanionProactivityManager()

        self.app_index = AppIndexer.build_index()
        self.memory_store = MemoryStore()
        from services.knowledge_index import KnowledgeIndexer, KnowledgeRetriever
        from services.mcp_client import MCPManager
        import atexit
        self.knowledge_indexer = KnowledgeIndexer(self.memory_store)
        self.knowledge_retriever = KnowledgeRetriever(self.memory_store)
        self.mcp_manager = MCPManager()
        atexit.register(self.mcp_manager.shutdown_all)
        self.tool_router = ToolRouter(
            self.app_index,
            memory_store=self.memory_store,
            llm_client=self.llm,
            mcp_manager=self.mcp_manager,
        )
        self.agent_loop = AgentLoop(
            llm_client=self.llm,
            tool_router=self.tool_router,
            tool_schemas=TOOL_SCHEMAS,
            max_steps=6,
        )

        self.pattern_memory = PatternMemory.load()
        self.event_logger = EventLogger()
        self.active_workspace = ""
        self.incognito = False
        self.current_session_id = self.memory_store.create_session("New Chat", workspace_path=self.active_workspace)
        self.history = []

        self.last_event = None
        self.last_response = None
        self.last_intent = None
        self.last_used_tools = ()
        self.last_metrics = {}
        self.last_attribution = None

    def set_active_workspace(self, path: str):
        ws = (path or "").strip()
        self.active_workspace = ws
        set_tool_workspace(ws)
        if self.current_session_id:
            self.memory_store.set_session_workspace(self.current_session_id, ws)

    def set_session_model(self, provider: str = None, model: str = None):
        self.llm.set_active_model(provider, model)
        val = f"{provider}|{model}" if provider and model else ""
        if self.current_session_id:
            self.memory_store.set_session_model(self.current_session_id, val)

    def set_incognito(self, enabled: bool):
        self.incognito = bool(enabled)

    def new_chat(self, workspace_path: str = None) -> str:
        ws = self.active_workspace if workspace_path is None else workspace_path
        self.active_workspace = ws
        set_tool_workspace(ws)
        self.llm.set_active_model(None, None)
        self.current_session_id = (
            "" if self.incognito else self.memory_store.create_session("New Chat", workspace_path=ws)
        )
        self.history = []
        self.last_intent = None
        self.last_used_tools = ()
        self.dynamic_state_manager.reset_session_transient()
        if not self.incognito:
            threading.Thread(
                target=self.knowledge_indexer.index_chat_sessions,
                kwargs={"exclude_session_id": self.current_session_id},
                daemon=True,
            ).start()
        return self.current_session_id

    def load_session(self, session_id: str) -> list:
        self.current_session_id = session_id
        self.history = self.memory_store.get_session_messages(session_id, limit=50)
        self.last_intent = None
        self.last_used_tools = ()
        ws = self.memory_store.get_session_workspace(session_id)
        self.active_workspace = ws
        set_tool_workspace(ws)
        saved_model = self.memory_store.get_session_model(session_id)
        if saved_model and "|" in saved_model:
            prov, mod = saved_model.split("|", 1)
            self.llm.set_active_model(prov, mod)
        else:
            self.llm.set_active_model(None, None)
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

    def _record_interaction(
        self,
        user_input: str,
        response_text: str,
        interaction_type: str,
        agent_result=None,
        interrupted: bool = False,
        cancelled: bool = False,
    ):
        event = self._build_interaction_event(
            user_input=user_input,
            response_text=response_text,
            interaction_type=interaction_type,
            interrupted=interrupted,
            cancelled=cancelled,
        )
        if agent_result is not None and agent_result.used_tools:
            # Reflect agent task reliability in EvolutionEngine
            event["directive_given"] = True
            if agent_result.cancelled or agent_result.had_errors:
                event["action_completed"] = False
                event["interaction_completed"] = False
                event["status"] = "cancelled" if agent_result.cancelled else "error"
                event["misjudgment_occurred"] = bool(agent_result.had_errors)
            else:
                event["action_completed"] = True
                event["interaction_completed"] = True
                event["status"] = "completed"
                event["insight_given"] = True
                event["insight_acknowledged"] = True

        self.event_logger.log_event(event)
        self.evolution_engine.process_event(event, self.state)
        self._update_pattern_memory(event)
        StateManager.save_state(self.state)
        self.last_event = event

    def _schedule_profile_extraction(self, user_input: str, response_text: str):
        t = threading.Thread(
            target=extract_profile_facts,
            args=(self.llm, self.memory_store, user_input, response_text),
            daemon=True,
        )
        t.start()

    def set_max_steps(self, max_steps: int):
        self.agent_loop.max_steps = max(1, min(int(max_steps), 15))

    def _get_workspace_instructions(self) -> str:
        import os

        if not self.active_workspace:
            return ""
        luna_md = os.path.join(self.active_workspace, "LUNA.md")
        if not os.path.isfile(luna_md):
            return ""
        try:
            with open(luna_md, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(4000).strip()
            if content:
                return f"Project Instructions (LUNA.md):\n{content}"
        except Exception:
            pass
        return ""

    def _maybe_summarize_session(self):
        if self.incognito or not self.current_session_id or len(self.history) < 24:
            return
        if len(self.history) % 12 != 0 and self.memory_store.get_session_summary(self.current_session_id):
            return

        snapshot = list(self.history[:-8])
        sid = self.current_session_id

        def _run():
            try:
                transcript = "\n".join(
                    f"{'User' if m['role'] == 'user' else 'Luna'}: {m['content'][:400]}"
                    for m in snapshot[-30:]
                )
                msgs = [
                    {
                        "role": "system",
                        "content": "Summarize the key facts, decisions, and open tasks from this conversation in 3-5 concise bullet points.",
                    },
                    {"role": "user", "content": transcript},
                ]
                summary = self.llm.generate_response(msgs, user_input="summarize", role="factual")
                if summary and "LLM unavailable" not in summary:
                    self.memory_store.set_session_summary(sid, summary)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True).start()

    def _persist_turn(
        self,
        user_input: str,
        response_text: str,
        interaction_type: str,
        agent_result=None,
        on_reflection=None,
    ):
        attr = self.llm.get_last_attribution() if hasattr(self.llm, "get_last_attribution") else None
        ext_media = getattr(self.tool_router, "last_extracted_media", None)
        if ext_media:
            attr = dict(attr) if isinstance(attr, dict) else {}
            attr["extracted_media"] = ext_media
            self.tool_router.last_extracted_media = None
        self.last_attribution = attr
        self.history.append({"role": "user", "content": user_input})
        self.history.append({"role": "assistant", "content": response_text})
        if self.incognito:
            return
        self.memory_store.add_message("user", user_input, session_id=self.current_session_id)
        self.memory_store.add_message(
            "assistant",
            response_text,
            session_id=self.current_session_id,
            metadata=attr,
        )
        self._record_interaction(user_input, response_text, interaction_type, agent_result=agent_result)
        self._schedule_profile_extraction(user_input, response_text)
        if interaction_type == "conversation":
            self._schedule_reflection(user_input, response_text, on_reflection=on_reflection)
        self._maybe_generate_smart_title(user_input, response_text)
        self._maybe_summarize_session()

    def _maybe_generate_smart_title(self, user_input: str, response_text: str):
        """Asynchronously summarize the 1st prompt into a crisp 2-5 word chat title."""
        if self.incognito or not self.current_session_id or len(self.history) != 2:
            return
        sid = self.current_session_id
        prompt_snip = (user_input or "").strip()[:300]
        reply_snip = (response_text or "").strip()[:200]
        if not prompt_snip or prompt_snip.startswith("[Attached:"):
            return

        def _run():
            try:
                msgs = [
                    {
                        "role": "system",
                        "content": (
                            "Summarize the user's opening prompt into a concise 2-5 word chat title in Title Case "
                            "(like ChatGPT or Antigravity, e.g. 'Vanessa Kirby Malice Look', 'Luna Wake-Word Fixes', "
                            "'Python Async Debugging'). Output ONLY the title with no quotes or trailing punctuation."
                        ),
                    },
                    {"role": "user", "content": f"Prompt: {prompt_snip}\nReply: {reply_snip}"},
                ]
                title = self.llm.generate_response(msgs, user_input="title", role="factual")
                if not title or "LLM unavailable" in title:
                    return
                clean = " ".join(title.strip().strip("\"'`.,:;!?").split())
                if 2 <= len(clean) <= 56:
                    self.memory_store.update_session_title(sid, clean)
            except Exception:
                pass

        threading.Thread(target=_run, daemon=True).start()

    def _build_tool_router_prompt(self) -> str:
        now_str = datetime.now().astimezone().isoformat()
        from utils.location import get_current_location
        loc = get_current_location()
        loc_str = f"{loc.get('city', '')}, {loc.get('region', '')}, {loc.get('country', '')}".strip(", ")
        profile_summary = self.memory_store.get_profile_summary()
        dirs_summary = self.memory_store.get_linked_directories_summary()
        active_ws = f"Active Project Workspace: {self.active_workspace}\n" if self.active_workspace else ""
        ws_instructions = self._get_workspace_instructions()
        return (
            "You are Luna's autonomous task planner & tool router. "
            f"Current local datetime: {now_str}. "
            + (f"User location: {loc_str}. " if loc_str else "")
            + (f"\n{active_ws}" if active_ws else "")
            + (f"\n{ws_instructions}\n" if ws_instructions else "")
            + (f"\n{profile_summary}\n" if profile_summary else "")
            + (f"\n{dirs_summary}\n" if dirs_summary else "")
            + "Use recent conversation context, the active project workspace, the user profile, and linked directories to resolve paths and follow-ups. "
            "For `web_search`: ALWAYS call `web_search` whenever the user asks about live/current events, "
            "recent facts, release dates, ratings/scores (Rotten Tomatoes, IMDb, etc.), box office, "
            "weather/prices/scores/versions, or says 'recheck'/'verify'. Never answer factual/release-date/rating queries from memory. "
            "Do NOT call `web_search` for greetings, casual personal chat, pure conceptual/coding explanations, or creative writing. "
            "For all other tools (desktop control, timers, downloading media from links or the clipboard, "
            "files, shell commands, memory, Calendar, Drive, Gmail, Tasks), call them ONLY when clearly requested. "
            "If the user replies with a browser name (e.g. 'brave', 'chrome', 'edge', 'firefox') after a download prompt, "
            "immediately call download_media again with cookies_browser set to that browser and the URL from recent history or clipboard. "
            "You may chain multiple steps across observations until the goal is complete. "
            "NEVER call system_power for greetings or goodbyes like 'bye'. "
            "NEVER call remember_fact on gibberish."
        )

    def _summarize_agent_result(self, user_input: str, agent_result) -> str:
        steps = agent_result.steps
        if len(steps) == 1 and steps[0].tool_name in INSTANT_TOOLS and steps[0].approved:
            return steps[0].output

        ext_media = getattr(self.tool_router, "last_extracted_media", None)
        if ext_media and any(s.tool_name == "download_media" and s.approved for s in steps):
            items = ext_media.get("items") or []
            n_img = sum(1 for it in items if not it.get("is_video"))
            n_vid = sum(1 for it in items if it.get("is_video"))
            title = ext_media.get("title") or ext_media.get("platform") or "Post"
            src_url = ext_media.get("resolved_url") or ""
            counts = []
            if n_img:
                counts.append(f"{n_img} image{'s' if n_img != 1 else ''}")
            if n_vid:
                counts.append(f"{n_vid} video{'s' if n_vid != 1 else ''}")
            count_str = " and ".join(counts) if counts else f"{len(items)} item(s)"
            src_pill = f" [`↗ Source`]({src_url})" if src_url else ""
            return f"Here is your requested post from **{title}** ({count_str}).{src_pill}"

        system_prompt = self._build_conversation_prompt()
        obs_lines = "\n".join(
            f"- Step {s.step} [{s.tool_name}] (approved={s.approved}): {s.output}"
            for s in steps
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    f"User request: {user_input}\n\n"
                    f"Tool execution log:\n{obs_lines}\n\n"
                    "Extract and present the main information cleanly and accurately in Luna's voice, like Perplexity/Google Search. "
                    "Always include exact dates, numbers, percentages, and scores present in the tool output rather than vague descriptions. "
                    "Use clean formatting (concise paragraphs or bullet points) and include clickable `[Title](url)` source links when URLs are in the tool output. "
                    "You CAN display images directly in this chat UI: whenever the tool output includes `Images:` URLs and pictures are helpful or requested, "
                    "include all of them on separate lines as `![Image](url)` (never say you cannot display images when `Images:` URLs are provided; never include image URLs in voice-only speech). "
                    "Avoid forced analogies or personal references, do not add unnecessary follow-up questions, "
                    "and mention any errors, denials, or required Google sign-in if relevant."
                ),
            },
        ]
        summary = self.llm.generate_response(
            messages,
            user_input=user_input,
            tool_mode=False,
            role=None,
        )
        # Extract (label, url, title_words) pairs from web_search tool output
        web_sources: list[tuple[str, str, set[str]]] = []
        seen_urls: set[str] = set()
        for s in steps:
            if s.tool_name == "web_search" and s.output:
                results_part = str(s.output).split("\n\nImages:", 1)[0]
                for title, u in re.findall(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", results_part):
                    u_clean = u.rstrip(".,;:")
                    if u_clean in seen_urls:
                        continue
                    seen_urls.add(u_clean)
                    # Google News titles often end with " - Publisher"; prefer publisher name
                    if " - " in title:
                        pub = title.rsplit(" - ", 1)[-1].strip()
                    else:
                        from urllib.parse import urlparse
                        pub = (urlparse(u_clean).netloc or "Source").replace("www.", "")
                    words = set(re.findall(r"[a-z0-9]{4,}", title.lower()))
                    web_sources.append((pub[:28], u_clean, words))
                for u in re.findall(r"https?://[^\s\)\]>\"']+", results_part):
                    u_clean = u.rstrip(".,;:")
                    if u_clean not in seen_urls:
                        seen_urls.add(u_clean)
                        from urllib.parse import urlparse
                        pub = (urlparse(u_clean).netloc or "Source").replace("www.", "")
                        web_sources.append((pub[:28], u_clean, set()))

        if web_sources:
            missing = [(lbl, u, w) for lbl, u, w in web_sources[:4] if u not in summary]
            if missing:
                paras = summary.split("\n\n")
                for lbl, u, kw in missing:
                    pill = f" [`↗ {lbl}`]({u})"
                    best_idx = 0
                    best_score = -1
                    for i, p in enumerate(paras):
                        if p.lstrip().startswith("!["):
                            continue
                        p_words = set(re.findall(r"[a-z0-9]{4,}", p.lower()))
                        score = len(kw & p_words)
                        if score > best_score:
                            best_score = score
                            best_idx = i
                    paras[best_idx] = paras[best_idx].rstrip() + pill
                summary = "\n\n".join(paras)
        # Ensure downloaded local media images and video links are always embedded in chat
        dl_img_urls: list[str] = []
        dl_vid_urls: list[str] = []
        for s in steps:
            if s.tool_name == "download_media" and s.output:
                raw_out = str(s.output)
                if "\n\nImages:\n" in raw_out:
                    imgs_part = raw_out.split("\n\nImages:\n", 1)[1].split("\n\nVideos:\n", 1)[0]
                    for u in re.findall(r"file:///[^\s\)\]>\"']+", imgs_part):
                        if u not in dl_img_urls and u not in summary:
                            dl_img_urls.append(u)
                if "\n\nVideos:\n" in raw_out:
                    vids_part = raw_out.split("\n\nVideos:\n", 1)[1]
                    for u in re.findall(r"file:///[^\s\)\]>\"']+", vids_part):
                        if u not in dl_vid_urls and u not in summary:
                            dl_vid_urls.append(u)
        if dl_vid_urls:
            vid_links = " · ".join(f"[▶ Video {i}]({u})" for i, u in enumerate(dl_vid_urls, start=1))
            summary = f"{summary.rstrip()}\n\n**Downloaded Videos:** {vid_links}"
        if dl_img_urls:
            summary = f"{summary.rstrip()}\n\n" + "\n".join(f"![Image]({u})" for u in dl_img_urls)
        return summary

    def _finalize_metrics(
        self,
        decision: IntentDecision,
        routing_latency_ms: float,
        used_tools: bool,
    ) -> dict:
        llm_metrics = (
            self.llm.get_turn_metrics()
            if hasattr(self.llm, "get_turn_metrics")
            else {}
        )
        ext_calls = int(llm_metrics.get("external_llm_calls", 0))
        loc_calls = int(llm_metrics.get("local_llm_calls", 0))
        metrics = {
            "intent": decision.intent,
            "requires_tool": decision.requires_tool,
            "used_tools": used_tools,
            "classification_latency_ms": round(decision.classification_latency_ms, 3),
            "routing_latency_ms": round(routing_latency_ms, 3),
            "model_init_time_ms": round(float(llm_metrics.get("model_init_time_ms", 0.0)), 3),
            "ttft_ms": round(float(llm_metrics.get("ttft_ms", 0.0)), 3),
            "generation_time_ms": round(float(llm_metrics.get("generation_time_ms", 0.0)), 3),
            "external_llm_calls": ext_calls,
            "local_llm_calls": loc_calls,
            "total_llm_calls": ext_calls + loc_calls,
        }
        self.last_metrics = metrics
        return metrics

    # =========================================
    # PUBLIC ENTRY POINT
    # =========================================

    def handle_user_input(
        self,
        user_input: str,
        on_step=None,
        approval_callback=None,
        cancel_check=None,
        interrupted_speech: str = "",
        on_reflection=None,
    ):
        self.proactivity_manager.note_user_activity()
        if hasattr(self.llm, "reset_turn_metrics"):
            self.llm.reset_turn_metrics()

        route_t0 = time.perf_counter()
        decision = IntentRouter.classify(
            user_input,
            history=self.history,
            last_intent=self.last_intent,
            last_used_tools=self.last_used_tools,
        )

        used_tools = False
        if decision.requires_tool:
            router_prompt = self._build_tool_router_prompt()
            agent_result = self.agent_loop.run(
                user_input=user_input,
                system_prompt=router_prompt,
                history=self.history,
                on_step=on_step,
                approval_callback=approval_callback,
                cancel_check=cancel_check,
            )
            routing_ms = (time.perf_counter() - route_t0) * 1000.0

            if agent_result.cancelled:
                self._finalize_metrics(decision, routing_ms, used_tools=bool(agent_result.used_tools))
                self.last_response = agent_result.response_text
                return agent_result.response_text

            if agent_result.used_tools:
                used_tools = True
                if on_step:
                    on_step("Summarizing results...")
                response_text = self._summarize_agent_result(user_input, agent_result)
                self._persist_turn(
                    user_input, response_text, "tool_execution", agent_result=agent_result
                )
                self.last_used_tools = tuple(s.tool_name for s in agent_result.steps)
            else:
                response_text = self._handle_conversation_mode(
                    user_input,
                    interrupted_speech=interrupted_speech,
                    on_reflection=on_reflection,
                )
                self.last_used_tools = ()
        else:
            routing_ms = (time.perf_counter() - route_t0) * 1000.0
            response_text = self._handle_conversation_mode(
                user_input,
                interrupted_speech=interrupted_speech,
                on_reflection=on_reflection,
            )
            self.last_used_tools = ()

        self.last_intent = decision.intent
        self._finalize_metrics(decision, routing_ms, used_tools=used_tools)
        self.last_response = response_text
        return response_text

    @classmethod
    def _needs_tool_router(cls, user_input: str) -> bool:
        return IntentRouter.classify(user_input).requires_tool

    def handle_user_input_stream(
        self,
        user_input: str,
        on_chunk=None,
        on_step=None,
        approval_callback=None,
        cancel_check=None,
        interrupted_speech: str = "",
        on_surface_ack=None,
        on_segment=None,
        on_reflection=None,
    ):
        """
        Streaming variant of handle_user_input(): runs AgentLoop only when
        IntentRouter determines an external capability is needed, or streams
        conversation tokens directly via Surface -> Deep -> Reflection.
        """
        self.proactivity_manager.note_user_activity()
        if hasattr(self.llm, "reset_turn_metrics"):
            self.llm.reset_turn_metrics()

        route_t0 = time.perf_counter()
        decision = IntentRouter.classify(
            user_input,
            history=self.history,
            last_intent=self.last_intent,
            last_used_tools=self.last_used_tools,
        )

        if decision.requires_tool:
            router_prompt = self._build_tool_router_prompt()
            agent_result = self.agent_loop.run(
                user_input=user_input,
                system_prompt=router_prompt,
                history=self.history,
                on_step=on_step,
                approval_callback=approval_callback,
                cancel_check=cancel_check,
            )
            routing_ms = (time.perf_counter() - route_t0) * 1000.0

            if agent_result.cancelled:
                self._finalize_metrics(decision, routing_ms, used_tools=bool(agent_result.used_tools))
                self.last_response = agent_result.response_text
                return agent_result.response_text

            if agent_result.used_tools:
                if on_step:
                    on_step("Summarizing results...")
                response_text = self._summarize_agent_result(user_input, agent_result)
                if on_chunk:
                    on_chunk(response_text)
                if on_segment:
                    spoken_only = re.sub(r"!\[[^\]]*\]\(https?://[^)\s]+\)", "", response_text).strip()
                    _, segs = parse_speech_segments(spoken_only)
                    for seg in segs:
                        on_segment(seg)
                self._persist_turn(
                    user_input, response_text, "tool_execution", agent_result=agent_result
                )
                self.last_intent = decision.intent
                self.last_used_tools = tuple(s.tool_name for s in agent_result.steps)
                self._finalize_metrics(decision, routing_ms, used_tools=True)
                self.last_response = response_text
                return response_text
        else:
            routing_ms = (time.perf_counter() - route_t0) * 1000.0

        # Tier 1: Surface reflex check
        surface = self.surface_layer.evaluate(
            user_input=user_input,
            voice_mode=True,
            llm_client=self.llm,
            interrupted_context=interrupted_speech,
        )
        if surface.status == "not_for_me":
            return ""

        surface_blurt = ""
        if surface.mode == "say+think" and surface.acknowledgement:
            surface_blurt = surface.acknowledgement
            if on_surface_ack:
                on_surface_ack(
                    SpeechSegment(
                        text=surface_blurt,
                        emotion=surface.emotion,
                        register=surface.register,
                        pause_after=0.2,
                    )
                )

        # Update DynamicState before building Deep prompt
        dyn = self.dynamic_state_manager.update_from_turn(
            user_input=user_input,
            evolution_state=self.state,
            surface_intent=surface.intent,
            interrupted=bool(interrupted_speech),
        )

        messages = self._build_deep_messages(
            user_input=user_input,
            voice_mode=True,
            surface_blurt=surface_blurt,
            interrupted_speech=interrupted_speech,
        )

        chunks = []
        for delta in self.llm.generate_response_stream(messages, user_input=user_input, tool_mode=False):
            if cancel_check and cancel_check():
                break
            chunks.append(delta)
            if on_chunk:
                on_chunk(delta)

        raw_response = "".join(chunks).strip()
        clean_response, segments = parse_speech_segments(
            raw_response,
            default_emotion=dyn.current_mood if dyn.current_mood in ("curious", "amused", "concerned", "playful", "warm") else "neutral",
            default_register=dyn.current_tone,
        )
        response_text = clean_response or raw_response

        if on_segment and not (cancel_check and cancel_check()):
            for seg in segments:
                on_segment(seg)

        self._persist_turn(
            user_input, response_text, "conversation", on_reflection=on_reflection
        )
        self.last_intent = decision.intent
        self.last_used_tools = ()
        self._finalize_metrics(decision, routing_ms, used_tools=False)
        self.last_response = response_text
        return response_text

    # =========================================
    # CONVERSATION MODE (UNCENSORED MODEL)
    # =========================================

    def _handle_conversation_mode(
        self,
        user_input: str,
        interrupted_speech: str = "",
        on_reflection=None,
    ):
        surface = self.surface_layer.evaluate(
            user_input=user_input,
            voice_mode=False,
            interrupted_context=interrupted_speech,
        )
        dyn = self.dynamic_state_manager.update_from_turn(
            user_input=user_input,
            evolution_state=self.state,
            surface_intent=surface.intent,
            interrupted=bool(interrupted_speech),
        )

        messages = self._build_deep_messages(
            user_input=user_input,
            voice_mode=False,
            interrupted_speech=interrupted_speech,
        )

        raw_response = self.llm.generate_response(
            messages,
            user_input=user_input,
            tool_mode=False,
        )
        clean_response, _ = parse_speech_segments(
            raw_response,
            default_emotion="neutral",
            default_register=dyn.current_tone,
        )
        response_text = clean_response or raw_response

        self._persist_turn(
            user_input,
            response_text,
            "conversation",
            on_reflection=on_reflection,
        )

        return response_text

    def _schedule_reflection(self, user_input: str, response_text: str, on_reflection=None):
        def _after(ref: dict):
            # Only apply validated evolution updates when reflection finds clear evidence
            if ref.get("insight_acknowledged"):
                ev = {
                    "insight_given": True,
                    "insight_acknowledged": True,
                    "directive_given": False,
                    "action_completed": False,
                    "user_resistance_level": float(ref.get("user_resistance", 0.2)),
                    "misjudgment_occurred": False,
                }
                self.evolution_engine.process_event(ev, self.state)
                StateManager.save_state(self.state)
            if on_reflection:
                on_reflection(ref)

        self.reflection_layer.schedule(
            llm_client=self.llm,
            user_input=user_input,
            assistant_response=response_text,
            dynamic_state_mgr=self.dynamic_state_manager,
            evolution_engine=self.evolution_engine,
            evolution_state=self.state,
            memory_store=self.memory_store,
            session_id=self.current_session_id,
            on_complete=_after,
        )

    # =========================================
    # SYSTEM PROMPT BUILDER
    # =========================================

    def _get_location_context(self) -> str:
        from utils.location import get_current_location
        loc = get_current_location()
        loc_str = f"{loc.get('city', '')}, {loc.get('region', '')}, {loc.get('country', '')}".strip(", ")
        return f"User Location: {loc_str}" if loc_str else ""

    def _get_memories_block(self, user_input: str, min_score: float = 0.22) -> str:
        blocks = []
        if hasattr(self.memory_store, "retrieve_relevant_memories"):
            try:
                mem = self.memory_store.retrieve_relevant_memories(
                    user_input,
                    session_id=self.current_session_id,
                    limit=5,
                    min_score=min_score,
                )
                if mem:
                    blocks.append(mem)
            except TypeError:
                mem = self.memory_store.retrieve_relevant_memories(
                    user_input,
                    session_id=self.current_session_id,
                    limit=5,
                )
                if mem:
                    blocks.append(mem)
            except Exception:
                pass

        try:
            hits = self.knowledge_retriever.search(user_input, scope="all", top_k=4, min_score=0.14)
            if hits:
                blocks.append(
                    "Relevant Local Knowledge Excerpts:\n"
                    + self.knowledge_retriever.format_hits(hits)
                )
        except Exception:
            pass

        return "\n\n".join(blocks)

    def _build_deep_messages(
        self,
        user_input: str,
        voice_mode: bool = False,
        surface_blurt: str = "",
        interrupted_speech: str = "",
    ) -> list:
        core_identity = self._load_file("core/persona/core_identity.txt")
        insights = PatternInterpreter.interpret(self.pattern_memory)
        decision = ContextRelevanceFilter.assess(
            user_input=user_input,
            history=self.history,
            memory_store=self.memory_store,
            session_id=self.current_session_id,
        )
        include_topic_ctx = bool(decision.should_retrieve_memories) and not decision.correction_mode
        directives = self.dynamic_state_manager.build_behavioral_directives(
            evolution_state=self.state,
            pattern_insights=insights,
            include_topic_context=include_topic_ctx,
        )
        memories_block = (
            self._get_memories_block(user_input, min_score=decision.min_memory_score)
            if decision.should_retrieve_memories
            else ""
        )
        location_context = self._get_location_context() if decision.include_location else ""
        if hasattr(self.memory_store, "get_filtered_profile_summary"):
            profile_summary = self.memory_store.get_filtered_profile_summary(
                user_input=user_input,
                include_personal_background=decision.include_personal_background,
                include_relevant_facts=decision.include_relevant_facts,
                include_all_facts=decision.include_all_facts,
            )
        else:
            profile_summary = self.memory_store.get_profile_summary()

        ws_instructions = self._get_workspace_instructions()
        if ws_instructions:
            profile_summary = (profile_summary + "\n\n" + ws_instructions).strip()

        if not self.incognito and self.current_session_id and len(self.history) > 12:
            sess_summary = self.memory_store.get_session_summary(self.current_session_id)
            if sess_summary:
                memories_block = (
                    f"Earlier Conversation Summary:\n{sess_summary}"
                    + (f"\n\n{memories_block}" if memories_block else "")
                )

        return self.deep_layer.build_messages(
            core_identity=core_identity,
            behavioral_directives=directives,
            history=self.history,
            user_input=user_input,
            memories_block=memories_block,
            location_context=location_context,
            profile_summary=profile_summary,
            voice_mode=voice_mode,
            surface_blurt=surface_blurt,
            interrupted_speech=interrupted_speech,
            ambiguous_reference=decision.ambiguous_clarification_hint,
            correction_mode=decision.correction_mode,
        )

    def _build_conversation_prompt(self):
        core_identity = self._load_file("core/persona/core_identity.txt")
        insights = PatternInterpreter.interpret(self.pattern_memory)
        directives = self.dynamic_state_manager.build_behavioral_directives(
            evolution_state=self.state,
            pattern_insights=insights,
            include_topic_context=False,
        )
        if hasattr(self.memory_store, "get_filtered_profile_summary"):
            profile_summary = self.memory_store.get_filtered_profile_summary(
                include_personal_background=False,
            )
        else:
            profile_summary = self.memory_store.get_profile_summary()

        ws_instructions = self._get_workspace_instructions()
        if ws_instructions:
            profile_summary = (profile_summary + "\n\n" + ws_instructions).strip()

        if not self.incognito and self.current_session_id and len(self.history) > 12:
            sess_summary = self.memory_store.get_session_summary(self.current_session_id)
            if sess_summary:
                memories_block = (
                    f"Earlier Conversation Summary:\n{sess_summary}"
                    + (f"\n\n{memories_block}" if memories_block else "")
                )
        today_str = datetime.now().strftime("%A, %B %d, %Y (%Y-%m-%d)")
        return (
            f"{core_identity}\n\n"
            f"Current Date & Time: {today_str}.\n\n"
            f"{directives}\n"
            "- Answer what was asked cleanly and proportionally; stop once answered.\n"
            "- Never use generic customer-service phrasing.\n"
            f"{profile_summary}"
        ).strip()

    def _load_file(self, path):
        import os
        from utils.paths import resource_path

        resolved = path if os.path.exists(path) else str(resource_path(path))
        with open(resolved, "r", encoding="utf-8") as f:
            return f.read()

    # =========================================
    # EVENT BUILDER
    # =========================================

    def _build_interaction_event(
        self,
        user_input,
        response_text,
        interaction_type,
        interrupted: bool = False,
        cancelled: bool = False,
    ):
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

        is_ok = bool(
            (response_text or "").strip()
            and not interrupted
            and not cancelled
            and not str(response_text).startswith("LLM unavailable")
        )
        status = "interrupted" if interrupted else ("cancelled" if cancelled else ("completed" if is_ok else "incomplete"))

        return {
            "timestamp": datetime.utcnow().isoformat(),
            "interaction_type": interaction_type,
            "task_context": "uncategorized",
            "emotional_signal_detected": "stable",
            "friction_type": "none",
            "directive_given": directive_given,
            "directive_strength": directive_strength,
            "action_completed": action_completed,
            "interaction_completed": is_ok,
            "status": status,
            "completion_latency_seconds": 0,
            "user_resistance_level": 0.2,
            "insight_given": False,
            "insight_acknowledged": False,
            "misjudgment_occurred": False,
        }
