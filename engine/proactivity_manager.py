from __future__ import annotations

import time
from typing import Any, Dict, Optional, Set


PROACTIVITY_INTERVALS_SEC = {
    "off": None,
    "low": 900.0,       # 15 minutes
    "balanced": 300.0,  # 5 minutes
    "high": 120.0,      # 2 minutes
}


class CompanionProactivityManager:
    """
    Governs COMPANION-level proactive check-ins and follow-ups without
    spamming, repeating questions, or interrupting active user work.
    """

    def __init__(self, frequency: str = "balanced"):
        self.frequency = frequency if frequency in PROACTIVITY_INTERVALS_SEC else "balanced"
        self._last_user_ts: float = time.monotonic()
        self._last_proactive_ts: float = 0.0
        self._asked_topics: Set[str] = set()

    def set_frequency(self, frequency: str) -> None:
        if frequency in PROACTIVITY_INTERVALS_SEC:
            self.frequency = frequency

    def note_user_activity(self) -> None:
        self._last_user_ts = time.monotonic()

    def can_initiate(
        self,
        evolution_state: Dict[str, Any],
        dynamic_state: Dict[str, Any],
        is_busy: bool = False,
        now: Optional[float] = None,
    ) -> bool:
        if is_busy or self.frequency == "off":
            return False
        if not bool(evolution_state.get("proactivity_enabled", False)):
            return False
        if not bool(dynamic_state.get("proactivity_eligibility", False)):
            return False

        min_interval = PROACTIVITY_INTERVALS_SEC.get(self.frequency)
        if min_interval is None:
            return False

        t = now if now is not None else time.monotonic()
        # Wait at least min_interval since last user activity and since last proactive message
        if (t - self._last_user_ts) < min_interval:
            return False
        if self._last_proactive_ts > 0 and (t - self._last_proactive_ts) < min_interval:
            return False

        # Must have meaningful context (pending follow-up or active topic not yet asked)
        follow_up = (dynamic_state.get("pending_follow_up") or "").strip()
        topic = (dynamic_state.get("active_topic") or "").strip()
        candidate_key = (follow_up or topic).lower()
        if not candidate_key or candidate_key in self._asked_topics:
            return False

        return True

    def generate_proactive_message(
        self,
        conversation_manager,
        is_busy: bool = False,
    ) -> Optional[str]:
        """
        Generate a single context-aware proactive follow-up if all gates pass.
        Returns None if conditions are not met.
        """
        dyn_snap = conversation_manager.dynamic_state_manager.snapshot()
        if not self.can_initiate(conversation_manager.state, dyn_snap, is_busy=is_busy):
            return None

        follow_up = (dyn_snap.get("pending_follow_up") or "").strip()
        topic = (dyn_snap.get("active_topic") or "").strip()
        candidate_key = (follow_up or topic).lower()

        core_identity = conversation_manager._load_file("core/persona/core_identity.txt")
        directives = conversation_manager.dynamic_state_manager.build_behavioral_directives(
            evolution_state=conversation_manager.state,
        )

        prompt_reason = (
            f"Pending follow-up: {follow_up}" if follow_up
            else f"Recent active topic: {topic}"
        )
        messages = [
            {
                "role": "system",
                "content": (
                    f"{core_identity}\n\n{directives}\n\n"
                    "You are initiating a brief, natural companion check-in after a quiet pause. "
                    "Ask one grounded, non-intrusive question or remark in 1-2 sentences. "
                    "Never use generic assistant greetings like 'How can I help you today?'"
                ),
            },
            {
                "role": "user",
                "content": f"[Proactive context: {prompt_reason}]",
            },
        ]

        try:
            reply = conversation_manager.llm.generate_response(
                messages,
                user_input=prompt_reason,
                tool_mode=False,
            )
            reply = (reply or "").strip()
            if not reply:
                return None

            self._last_proactive_ts = time.monotonic()
            self._asked_topics.add(candidate_key)
            # Clear consumed pending_follow_up so it is not repeated
            conversation_manager.dynamic_state_manager.apply_reflection({"clear_follow_up": True})
            conversation_manager.history.append({"role": "assistant", "content": reply})
            conversation_manager.memory_store.add_message(
                "assistant",
                reply,
                session_id=conversation_manager.current_session_id,
            )
            return reply
        except Exception:
            return None
