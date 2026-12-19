from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set


_EXPLICIT_MEMORY_RE = re.compile(
    r"\b("
    r"we discussed|we talked about|we spoke about|we covered|"
    r"you said|you mentioned|you told me|i told you|i mentioned|i said|"
    r"remember when|remember that|do you remember|from earlier|last time|"
    r"previous conversation|previous chat|the previous one|earlier discussion|"
    r"continue from|pick up where|where we stopped|where we left off|"
    r"that project|the model we|what did i say|back to our"
    r")\b",
    re.IGNORECASE,
)

_PERSONAL_QUERY_RE = re.compile(
    r"\b("
    r"my work|my job|my role|my career|my background|my project|my projects|"
    r"my goals?|my app|my assistant|my code|my model|my models|my research|"
    r"about me|who am i|my name|my nickname|my email|my schedule|"
    r"my working hours|my timezone|my preferences?"
    r")\b",
    re.IGNORECASE,
)

_CONTINUATION_RE = re.compile(
    r"\b(continue|resume|keep going|pick up|next step|back to|let'?s work on)\b",
    re.IGNORECASE,
)

_USER_CORRECTION_RE = re.compile(
    r"\b("
    r"why are you (suddenly )?(asking|talking|bringing)|"
    r"why did you (ask|say|bring|mention)|"
    r"what kind of reply|what did you mean by|"
    r"that'?s (completely )?(unrelated|irrelevant|off[- ]?topic)|"
    r"completely unrelated|off[- ]?topic|"
    r"just answer (the|my) question|stick to the question|"
    r"you'?re overcomplicating|stop (assuming|connecting)"
    r")\b",
    re.IGNORECASE,
)

_LOCATION_QUERY_RE = re.compile(
    r"\b("
    r"weather|forecast|temperature|nearby|near me|around here|"
    r"local time|timezone|time zone|where am i|my location|what city|"
    r"directions|traffic|restaurants?|cafes?"
    r")\b",
    re.IGNORECASE,
)

_DEICTIC_PHRASE_RE = re.compile(
    r"\b(these|those)\s+([a-z]{2,})\b|\b(this|that)\s+(one|thing|topic|project|model|idea|issue|bug)\b",
    re.IGNORECASE,
)

_TEMPORAL_OR_IDIOM_FOLLOWUPS: Set[str] = {
    "days",
    "moments",
    "times",
    "years",
    "months",
    "weeks",
    "things",  # handled only if genuinely vague; keep "these things" as deictic
}

_IDIOM_EXCLUSIONS = re.compile(
    r"\b(these days|those days|this morning|this afternoon|this evening|"
    r"this week|this month|this year|this weekend|this time|that time|"
    r"this way|that way)\b",
    re.IGNORECASE,
)

_STOPWORDS: Set[str] = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "can", "may", "might", "i", "me", "my", "you", "your",
    "we", "our", "they", "them", "their", "it", "its", "this", "that",
    "these", "those", "what", "which", "who", "whom", "how", "why", "when",
    "where", "tell", "explain", "about", "behind", "give", "show", "please",
    "just", "really", "very", "some", "any", "all", "more", "most",
}


def _meaningful_tokens(text: str) -> Set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }


@dataclass(frozen=True)
class ContextDecision:
    """Relevance assessment controlling what background/memory reaches the LLM."""

    intent_mode: str
    should_retrieve_memories: bool
    min_memory_score: float
    include_personal_background: bool
    include_relevant_facts: bool
    include_all_facts: bool
    include_location: bool
    ambiguous_clarification_hint: bool
    reason: str
    correction_mode: bool = False


class ContextRelevanceFilter:
    """
    Determines which contextual sources (cross-session memories, profile background,
    learned facts, location) are genuinely relevant to the user's current message.
    """

    @classmethod
    def assess(
        cls,
        user_input: str,
        history: Optional[Sequence[Dict[str, str]]] = None,
        memory_store=None,
        session_id: Optional[str] = None,
    ) -> ContextDecision:
        text = (user_input or "").strip()
        hist = list(history or [])
        has_history = len(hist) > 0

        explicit_memory = bool(_EXPLICIT_MEMORY_RE.search(text))
        personal_query = bool(_PERSONAL_QUERY_RE.search(text))
        continuation = bool(_CONTINUATION_RE.search(text))
        user_correction = bool(_USER_CORRECTION_RE.search(text))
        include_location = bool(_LOCATION_QUERY_RE.search(text))

        # 0. User is pointing out an irrelevant or off-topic reply
        if user_correction and not personal_query:
            return ContextDecision(
                intent_mode="user_correction",
                should_retrieve_memories=False,
                min_memory_score=1.0,
                include_personal_background=False,
                include_relevant_facts=False,
                include_all_facts=False,
                include_location=False,
                ambiguous_clarification_hint=False,
                correction_mode=True,
                reason="User pointed out an irrelevant/off-topic reply; acknowledge briefly and correct without defending.",
            )

        # Check if query meaningfully overlaps with stored profile role/goals/facts
        q_tokens = _meaningful_tokens(text)
        fact_overlap = cls._has_profile_overlap(q_tokens, memory_store)

        # 1. Explicit reference to a past discussion or memory
        if explicit_memory:
            return ContextDecision(
                intent_mode="explicit_memory_ref",
                should_retrieve_memories=True,
                min_memory_score=0.22,
                include_personal_background=personal_query,
                include_relevant_facts=True,
                include_all_facts=personal_query,
                include_location=include_location,
                ambiguous_clarification_hint=False,
                reason="Explicit reference to prior discussion or memory.",
            )

        # 2. Explicit personal/project query or continuation of an ongoing project
        if personal_query or (continuation and (not has_history or fact_overlap)):
            return ContextDecision(
                intent_mode="personal_or_project",
                should_retrieve_memories=True,
                min_memory_score=0.24,
                include_personal_background=True,
                include_relevant_facts=True,
                include_all_facts=personal_query,
                include_location=include_location,
                ambiguous_clarification_hint=False,
                reason="Personal, profile, or ongoing project request.",
            )

        # 3. Unresolved deictic/ambiguous reference in a fresh conversation (no prior turns)
        if not has_history and cls._is_unresolved_deictic(text):
            return ContextDecision(
                intent_mode="ambiguous_reference",
                should_retrieve_memories=False,
                min_memory_score=1.0,
                include_personal_background=False,
                include_relevant_facts=False,
                include_all_facts=False,
                include_location=include_location,
                ambiguous_clarification_hint=True,
                reason="Unresolved deictic reference in a new conversation; clarify instead of guessing.",
            )

        # 4. Ongoing conversation follow-up (current session history is already provided)
        if has_history:
            return ContextDecision(
                intent_mode="continuation",
                should_retrieve_memories=fact_overlap,
                min_memory_score=0.45,
                include_personal_background=False,
                include_relevant_facts=fact_overlap,
                include_all_facts=False,
                include_location=include_location,
                ambiguous_clarification_hint=False,
                reason="Ongoing session follow-up; prioritize current session history.",
            )

        # 5. Standalone general question in a fresh conversation
        return ContextDecision(
            intent_mode="standalone_general",
            should_retrieve_memories=fact_overlap,
            min_memory_score=0.48,
            include_personal_background=False,
            include_relevant_facts=fact_overlap,
            include_all_facts=False,
            include_location=include_location,
            ambiguous_clarification_hint=False,
            reason="Standalone general query; omit unrelated history and personal background.",
        )

    @staticmethod
    def _is_unresolved_deictic(text: str) -> bool:
        if not text:
            return False
        cleaned = _IDIOM_EXCLUSIONS.sub("", text)
        # If the user defines what they mean with a colon or list, it's not unresolved
        if ":" in cleaned:
            return False
        m = _DEICTIC_PHRASE_RE.search(cleaned)
        if not m:
            return False
        noun = (m.group(2) or m.group(4) or "").lower()
        if noun in {"days", "moments", "times", "years", "months", "weeks"}:
            return False
        return True

    @staticmethod
    def _has_profile_overlap(q_tokens: Set[str], memory_store) -> bool:
        if not q_tokens or memory_store is None:
            return False
        try:
            profile = memory_store.get_profile()
            facts = memory_store.get_facts_detailed()
        except Exception:
            return False

        profile_text_parts: List[str] = []
        for field in ("role", "goals"):
            val = (profile.get(field) or "").strip()
            if val:
                profile_text_parts.append(val)
        for f in facts:
            profile_text_parts.append(f"{f.get('key', '')} {f.get('value', '')}")

        for part in profile_text_parts:
            p_tokens = _meaningful_tokens(part)
            if len(q_tokens & p_tokens) >= 2:
                return True
        return False
