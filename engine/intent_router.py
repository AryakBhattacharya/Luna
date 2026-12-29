from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Sequence, Tuple


INTENT_NORMAL_CONVERSATION = "normal_conversation"
INTENT_CONTEXTUAL_FOLLOWUP = "contextual_followup"
INTENT_CODING_DEBUGGING = "coding_debugging"
INTENT_COMPLEX_REASONING = "complex_reasoning"
INTENT_EXTERNAL_RETRIEVAL = "external_retrieval"
INTENT_WEB_SEARCH = "web_search"
INTENT_TOOL_EXECUTION = "tool_execution"
INTENT_FACTUAL_VERIFICATION = "factual_verification"


@dataclass(frozen=True)
class IntentDecision:
    """Result of deterministic intent-first routing."""

    intent: str
    requires_tool: bool
    reason: str
    classification_latency_ms: float = 0.0
    preferred_tools: Tuple[str, ...] = field(default_factory=tuple)


class IntentRouter:
    """
    Lightweight, deterministic intent-first router.
    Distinguishes between conversational, coding, reasoning, follow-up, and
    genuinely tool-dependent requests in < 1 ms without external LLM calls.
    """

    # Explicit web search or live/time-sensitive info
    _EXPLICIT_SEARCH_RE = re.compile(
        r"\b(search\s+(?:the\s+)?web|google\s+(?:for|this|that|it)?|look\s+up\s+online|"
        r"web\s+search|search\s+online|find\s+online|"
        r"pull\s+up\s+(?:(?:the|some|those|these)\s+)?(?:of\s+\w+\s+)?(?:stills|photos|pictures|images|pics|info|details)|"
        r"(?:show|find|get|fetch)\s+(?:me\s+)?(?:(?:the|some|those|these)\s+)?(?:stills|photos|pictures|images|pics))\b",
        re.IGNORECASE,
    )

    _FACTUAL_VERIFICATION_RE = re.compile(
        r"\b(verify|recheck|re-check|fact[- ]?check|double[- ]?check|"
        r"confirm\s+(?:whether|if|that)|is\s+it\s+true\s+that)\b",
        re.IGNORECASE,
    )

    _LIVE_INFO_RE = re.compile(
        r"\b(weather|forecast|temperature\s+(?:in|at|for)|stock\s+price|share\s+price|"
        r"bitcoin\s+price|crypto\s+price|exchange\s+rate|box\s+office|rotten\s+tomatoes|metacritic|"
        r"imdb(?:\s+(?:score|rating))?|ratings?|reviews?|release\s+date|"
        r"latest\s+(?:\w+\s+){0,3}(?:version|release|news|update|score|look|rating)|"
        r"new\s+(?:[\w'’]+\s+){1,4}(?:series|show|movie|film|season|game|album|book)|"
        r"last\s+look\s+(?:in|at|of)|have\s+you\s+seen\s+.{3,60}\b(?:look|outfit|trailer|scene|stills)\b|"
        r"current\s+(?:\w+\s+){0,3}(?:version|price|score|rating|ceo|president|prime\s+minister|champion)|"
        r"who\s+won|score\s+of|match\s+yesterday|news\s+today|today'?s\s+news|"
        r"daily\s+briefing)\b",
        re.IGNORECASE,
    )

    # Specific real-world entity attribute queries (e.g. "What's Sydney Sweeney's height?")
    _ENTITY_FACT_QUERY_RE = re.compile(
        r"\b(?:[Ww]hat(?:'s|\s+is)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*'s\s+"
        r"(?:height|age|net\s+worth|birthday|husband|wife|partner|salary|movie|film|album))"
        r"|\b(?:[Hh]ow\s+(?:tall|old)\s+is\s+[A-Z][a-z]+)"
        r"|\b(?:[Ww]hen\s+(?:was|did)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+(?:born|die|release|released|founded|start))\b",
    )

    # External information retrieval (Gmail, Calendar, Drive, Tasks, workspace files/grep)
    _EXTERNAL_RETRIEVAL_RE = re.compile(
        r"\b(gmail|my\s+emails?|unread\s+emails?|inbox|send\s+(?:an?\s+)?email|draft\s+(?:an?\s+)?email|"
        r"my\s+calendar|upcoming\s+events?|schedule\s+(?:a\s+)?meeting|create\s+(?:an?\s+)?event|"
        r"delete\s+(?:the\s+)?event|google\s+drive|my\s+drive|upload\s+to\s+drive|download\s+from\s+drive|"
        r"my\s+tasks?|todo\s+list|to-do\s+list|add\s+(?:a\s+)?task|complete\s+(?:the\s+)?task|"
        r"read\s+(?:the\s+)?file|open\s+(?:the\s+)?file|list\s+files|search\s+files|grep\s+for|"
        r"find\s+in\s+(?:the\s+)?(?:repo|workspace|codebase|project))\b",
        re.IGNORECASE,
    )

    # Direct tool execution (desktop, OS, media, timer, screenshot, clipboard, download, shell)
    _TOOL_EXECUTION_RE = re.compile(
        r"\b(set\s+(?:a\s+)?timer|start\s+(?:a\s+)?timer|alarm\s+for|"
        r"(?:turn|set)\s+(?:the\s+)?volume|volume\s+(?:up|down|mute)|mute\s+(?:the\s+)?(?:audio|sound|volume)|"
        r"(?:set|change)\s+(?:the\s+)?brightness|"
        r"play\s+(?:music|spotify)|pause\s+(?:the\s+)?(?:music|media|video)|resume\s+(?:the\s+)?(?:music|media|video)|next\s+track|previous\s+track|"
        r"(?:open|launch|close|focus|start)\s+(?:the\s+)?(?:app|application|browser|web\s+browser|chrome|firefox|edge|brave|notepad|calculator|spotify|discord|vscode|vs\s+code|code|terminal|explorer|steam|whatsapp|telegram|notion|obsidian|slack|vlc|obs|settings|camera|clock)|"
        r"^\s*(?:please\s+)?(?:open|launch)\s+(?!the\s+file\b|this\s+file\b|file\b|a\s+new\s+chat\b|new\s+chat\b|my\s+)[a-z0-9][a-z0-9 ._-]{1,35}[.!?]*$|"
        r"take\s+(?:a\s+)?screenshot|screenshot\s+(?:my|the)\s+screen|"
        r"analyze\s+(?:my|the)\s+screen|what'?s\s+on\s+my\s+screen|"
        r"read\s+(?:my\s+)?clipboard|copy\s+to\s+clipboard|"
        r"download\s+(?:this|the|that)?\s*(?:video|audio|media|mp3|mp4|file|url|link)|"
        r"https?://\S+|"
        r"(?:run|execute)\s+(?:the\s+)?(?:shell|command|script|powershell|bash|pytest|tests)|"
        r"system\s+info|cpu\s+usage|ram\s+usage|battery\s+level|"
        r"shutdown|restart\s+(?:the\s+)?(?:pc|computer)|lock\s+(?:the\s+)?(?:pc|screen)|sleep\s+mode|"
        r"remember\s+(?:that|this)|save\s+(?:this|that)\s+to\s+memory|"
        r"write\s+(?:to\s+)?(?:the\s+)?file|edit\s+(?:the\s+)?file|delete\s+(?:the\s+)?file)\b",
        re.IGNORECASE,
    )

    # Coding & debugging (conceptual/conversational unless workspace file/shell tool requested above)
    _CODING_RE = re.compile(
        r"\b(python|javascript|typescript|java|c\+\+|rust|golang|sql|html|css|regex|"
        r"function|class|method|variable|loop|recursion|algorithm|data\s+structure|"
        r"bug|debug|stack\s+trace|traceback|exception|syntax\s+error|typeerror|valueerror|"
        r"refactor|unit\s+test|pytest|api|endpoint|json|git|docker|async|await)\b",
        re.IGNORECASE,
    )

    # Complex reasoning
    _REASONING_RE = re.compile(
        r"\b(compare|comparison|pros\s+and\s+cons|trade-?offs?|analyze|analysis|"
        r"architecture|design\s+a|step[- ]by[- ]step|prove|derive|evaluate|"
        r"explain\s+(?:why|how)\s+.+\s+works|difference\s+between)\b",
        re.IGNORECASE,
    )

    # Contextual follow-up markers when history exists
    _FOLLOWUP_RE = re.compile(
        r"^(?:why\??|how\??|what\s+about\b|and\s+(?:what|how|why)\b|"
        r"tell\s+me\s+more|go\s+on|continue|elaborate|explain\s+that|"
        r"can\s+you\s+clarify|what\s+do\s+you\s+mean)\b",
        re.IGNORECASE,
    )

    # Short browser reply after download_media prompt (e.g. "brave", "chrome", "edge", "firefox")
    _BROWSER_COOKIE_REPLY_RE = re.compile(r"^(?:brave|chrome|edge|firefox|opera)$", re.IGNORECASE)

    @classmethod
    def classify(
        cls,
        user_input: str,
        history: Optional[Sequence[Dict[str, str]]] = None,
        last_intent: Optional[str] = None,
        last_used_tools: Optional[Sequence[str]] = None,
    ) -> IntentDecision:
        t0 = time.perf_counter()
        text = (user_input or "").strip()

        if not text:
            return IntentDecision(
                intent=INTENT_NORMAL_CONVERSATION,
                requires_tool=False,
                reason="Empty input.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        has_history = bool(history)
        prev_tools = tuple(last_used_tools or ())

        # 1. Explicit factual verification
        if cls._FACTUAL_VERIFICATION_RE.search(text):
            return IntentDecision(
                intent=INTENT_FACTUAL_VERIFICATION,
                requires_tool=True,
                reason="Explicit factual verification requested.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
                preferred_tools=("web_search",),
            )

        # 2. Explicit web search or live/time-sensitive info
        if cls._EXPLICIT_SEARCH_RE.search(text) or cls._LIVE_INFO_RE.search(text) or cls._ENTITY_FACT_QUERY_RE.search(text):
            return IntentDecision(
                intent=INTENT_WEB_SEARCH,
                requires_tool=True,
                reason="Explicit web search or live/verifiable factual query.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
                preferred_tools=("web_search",),
            )

        # 3. External information retrieval (Google Workspace, local files/grep)
        if cls._EXTERNAL_RETRIEVAL_RE.search(text):
            return IntentDecision(
                intent=INTENT_EXTERNAL_RETRIEVAL,
                requires_tool=True,
                reason="External service or workspace file retrieval requested.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 4. Direct tool execution (system control, timers, apps, downloads, shell)
        if cls._TOOL_EXECUTION_RE.search(text):
            return IntentDecision(
                intent=INTENT_TOOL_EXECUTION,
                requires_tool=True,
                reason="Direct tool or system action requested.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 4b. Context-aware cookie browser reply after download_media
        if has_history and "download_media" in prev_tools and cls._BROWSER_COOKIE_REPLY_RE.match(text):
            return IntentDecision(
                intent=INTENT_TOOL_EXECUTION,
                requires_tool=True,
                reason="Follow-up browser selection for media download.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
                preferred_tools=("download_media",),
            )

        # 5. Coding and debugging (handled directly by conversational model)
        if cls._CODING_RE.search(text):
            return IntentDecision(
                intent=INTENT_CODING_DEBUGGING,
                requires_tool=False,
                reason="Coding/debugging request routed directly to conversational model.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 6. Complex reasoning (handled directly by conversational model)
        if cls._REASONING_RE.search(text):
            return IntentDecision(
                intent=INTENT_COMPLEX_REASONING,
                requires_tool=False,
                reason="Complex reasoning request routed directly to conversational model.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 7. Contextual follow-ups (handled directly by conversational model with history)
        if has_history and cls._FOLLOWUP_RE.search(text):
            return IntentDecision(
                intent=INTENT_CONTEXTUAL_FOLLOWUP,
                requires_tool=False,
                reason="Contextual follow-up routed directly to conversational model.",
                classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 8. Default: normal conversation -> directly to conversational model
        return IntentDecision(
            intent=INTENT_NORMAL_CONVERSATION,
            requires_tool=False,
            reason="Default conversational route (no external tool required).",
            classification_latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
