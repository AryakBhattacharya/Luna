from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from utils.paths import app_data_path


VALID_MOODS = (
    "calm",
    "curious",
    "amused",
    "warm",
    "focused",
    "playful",
    "concerned",
    "skeptical",
)

VALID_TONES = ("casual", "polite", "serious", "warm", "whisper")

VALID_INTENTS = (
    "converse",
    "explore",
    "challenge",
    "support",
    "follow_up",
    "acknowledge",
)

# Moods incompatible with a serious/concerned tone are softened automatically.
_TONE_MOOD_COMPAT = {
    "serious": {"calm", "focused", "concerned", "skeptical", "curious"},
    "warm": {"warm", "calm", "curious", "concerned", "amused"},
    "casual": set(VALID_MOODS),
    "polite": {"calm", "curious", "warm", "focused", "concerned"},
    "whisper": {"calm", "warm", "concerned", "curious"},
}


def _clamp01(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 4)


def _smooth(current: float, target: float, max_step: float = 0.2) -> float:
    delta = max(-max_step, min(max_step, target - current))
    return _clamp01(current + delta)


@dataclass
class DynamicState:
    current_mood: str = "calm"
    emotional_intensity: float = 0.35
    engagement_level: float = 0.55
    curiosity_level: float = 0.5
    conversational_energy: float = 0.55
    current_tone: str = "casual"
    interaction_intent: str = "converse"
    active_topic: str = ""
    pending_follow_up: str = ""
    proactivity_eligibility: bool = False
    last_interaction_at: str = ""
    turn_count_session: int = 0
    recent_observations: List[str] = field(default_factory=list)


class DynamicStateManager:
    """
    Manages Luna's transient conversational state separately from permanent
    EvolutionEngine personality traits, and translates both into active
    behavioural calibration for the Deep Conversation Layer.
    """

    def __init__(self, state_path: Optional[str] = None):
        self._lock = threading.RLock()
        if state_path is None:
            state_path = str(app_data_path("core/state/dynamic_state.json"))
        self.state_path = state_path
        self.state = self._load()

    def _load(self) -> DynamicState:
        if self.state_path and self.state_path != ":memory:" and os.path.exists(self.state_path):
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                ds = DynamicState()
                for k, v in raw.items():
                    if hasattr(ds, k):
                        setattr(ds, k, v)
                if ds.current_mood not in VALID_MOODS:
                    ds.current_mood = "calm"
                if ds.current_tone not in VALID_TONES:
                    ds.current_tone = "casual"
                if ds.interaction_intent not in VALID_INTENTS:
                    ds.interaction_intent = "converse"
                return ds
            except Exception:
                pass
        return DynamicState()

    def save(self) -> None:
        if not self.state_path or self.state_path == ":memory:":
            return
        with self._lock:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(asdict(self.state), f, indent=2)
            os.replace(tmp, self.state_path)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return asdict(self.state)

    def reset_session_transient(self) -> None:
        with self._lock:
            self.state.turn_count_session = 0
            self.state.interaction_intent = "converse"
            self.state.emotional_intensity = _smooth(self.state.emotional_intensity, 0.35, 0.25)
            self.save()

    def update_from_turn(
        self,
        user_input: str,
        evolution_state: Dict[str, Any],
        surface_intent: str = "general",
        interrupted: bool = False,
    ) -> DynamicState:
        """
        Smoothly update transient mood, tone, curiosity, and engagement based on
        the incoming user turn and current EvolutionEngine traits.
        """
        with self._lock:
            s = self.state
            text = (user_input or "").strip()
            low = text.lower()
            s.turn_count_session += 1
            s.last_interaction_at = datetime.now(timezone.utc).isoformat()

            trust = float(evolution_state.get("trust_level", 0.5))
            dominance = float(evolution_state.get("dominance_level", 0.35))
            resistance = float(evolution_state.get("recent_resistance_level", 0.2))
            proactive_flag = bool(evolution_state.get("proactivity_enabled", False))

            # Engagement rises with substantive user messages
            word_count = len(text.split())
            target_engagement = 0.72 if word_count >= 12 else (0.58 if word_count >= 4 else 0.45)
            s.engagement_level = _smooth(s.engagement_level, target_engagement, 0.15)

            # Determine mood & tone smoothly without random jumps
            has_question = "?" in text or surface_intent == "question"
            distress_cues = any(w in low for w in ("stressed", "anxious", "worried", "tired", "overwhelmed", "sad", "stuck", "frustrated"))
            playful_cues = any(w in low for w in ("haha", "lol", "joke", "funny", "tease", "kidding", "wild"))
            challenge_cues = any(w in low for w in ("disagree", "wrong", "no way", "actually", "but why", "makes no sense"))

            if interrupted:
                s.current_mood = "focused"
                s.current_tone = "casual" if trust >= 0.4 else "polite"
                s.interaction_intent = "acknowledge"
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.45, 0.15)
            elif distress_cues:
                s.current_mood = "concerned"
                s.current_tone = "warm" if trust >= 0.35 else "calm" if "calm" in VALID_TONES else "polite"
                s.interaction_intent = "support"
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.55, 0.15)
            elif challenge_cues or resistance > 0.55:
                s.current_mood = "skeptical"
                s.current_tone = "serious" if dominance >= 0.5 else "casual"
                s.interaction_intent = "challenge"
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.5, 0.15)
            elif playful_cues and trust >= 0.3:
                s.current_mood = "amused" if s.current_mood != "playful" else "playful"
                s.current_tone = "casual"
                s.interaction_intent = "converse"
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.6, 0.15)
            elif has_question:
                s.current_mood = "curious"
                s.current_tone = "casual" if trust >= 0.35 else "polite"
                s.interaction_intent = "explore"
                s.curiosity_level = _smooth(s.curiosity_level, 0.75, 0.15)
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.45, 0.15)
            else:
                target_mood = "warm" if trust >= 0.6 else "calm"
                s.current_mood = target_mood
                s.current_tone = "casual" if trust >= 0.35 else "polite"
                s.interaction_intent = "converse"
                s.emotional_intensity = _smooth(s.emotional_intensity, 0.4, 0.1)

            # Enforce tone-mood consistency
            allowed_moods = _TONE_MOOD_COMPAT.get(s.current_tone, set(VALID_MOODS))
            if s.current_mood not in allowed_moods:
                s.current_mood = "calm"

            # Conversational energy gently tracks engagement and session momentum
            target_energy = 0.45 + 0.35 * s.engagement_level
            s.conversational_energy = _smooth(s.conversational_energy, target_energy, 0.12)

            # Proactivity eligibility requires both evolution readiness and active engagement
            s.proactivity_eligibility = proactive_flag and s.engagement_level >= 0.45

            self.save()
            return s

    def apply_reflection(self, reflection: Dict[str, Any]) -> None:
        """Apply validated observations from the background ReflectionLayer."""
        if not isinstance(reflection, dict):
            return
        with self._lock:
            s = self.state
            topic = (reflection.get("active_topic") or "").strip()
            if topic:
                s.active_topic = topic[:120]

            follow_up = (reflection.get("pending_follow_up") or "").strip()
            if follow_up:
                s.pending_follow_up = follow_up[:200]
            elif reflection.get("clear_follow_up"):
                s.pending_follow_up = ""

            obs = (reflection.get("observation") or "").strip()
            if obs and obs not in s.recent_observations:
                s.recent_observations = (s.recent_observations + [obs[:180]])[-5:]

            mood_hint = (reflection.get("mood_hint") or "").strip().lower()
            if mood_hint in VALID_MOODS:
                allowed = _TONE_MOOD_COMPAT.get(s.current_tone, set(VALID_MOODS))
                if mood_hint in allowed:
                    s.current_mood = mood_hint

            self.save()

    def build_behavioral_directives(
        self,
        evolution_state: Dict[str, Any],
        pattern_insights: Optional[List[str]] = None,
        include_topic_context: bool = True,
    ) -> str:
        """
        Translate EvolutionEngine statistics, PatternInterpreter insights, and
        DynamicState into concrete, non-contradictory behavioural guidance.
        """
        with self._lock:
            s = self.state
            dominance = float(evolution_state.get("dominance_level", 0.35))
            trust = float(evolution_state.get("trust_level", 0.5))
            resistance = float(evolution_state.get("recent_resistance_level", 0.2))
            dir_success = float(evolution_state.get("directive_success_rate", 0.5))
            proactive = bool(evolution_state.get("proactivity_enabled", False))
            warmth_rec = float(evolution_state.get("warmth_recovery_rate", 0.6))

            lines: List[str] = ["Dynamic Companion State & Behavioural Calibration:"]

            # Trust -> familiarity & candidness
            if trust >= 0.65:
                lines.append(
                    "- Familiarity is high: speak naturally and candidly, share independent opinions freely, "
                    "and use dry humor or light teasing when appropriate."
                )
            elif trust >= 0.35:
                lines.append(
                    "- Familiarity is moderate: be warm, observant, and conversational while earning deeper openness."
                )
            else:
                lines.append(
                    "- Familiarity is still developing: stay composed, attentive, and grounded without forced intimacy."
                )

            # Dominance + directive_success_rate -> assertiveness
            if dominance >= 0.65 and dir_success >= 0.55:
                lines.append(
                    "- Assertiveness is high: be direct, concise, and decisive when offering guidance; "
                    "back up suggestions with clear reasoning."
                )
            elif dominance >= 0.4:
                lines.append(
                    "- Assertiveness is balanced: offer clear perspectives and gentle course-corrections without being overbearing."
                )
            else:
                lines.append(
                    "- Assertiveness is light: be natural, grounded, and direct without forcing follow-up questions."
                )

            # Resistance -> willingness to challenge vs. warmth recovery
            if resistance >= 0.55:
                lines.append(
                    f"- User resistance is elevated (warmth_recovery={warmth_rec:.2f}): avoid pushing commands; "
                    "acknowledge friction calmly, ask clarifying questions, or challenge assumptions gently."
                )
            else:
                lines.append(
                    "- Share an independent perspective or challenge weak assumptions only when directly relevant."
                )

            # Transient Dynamic State
            lines.append(
                f"- Current state: mood={s.current_mood} (intensity={s.emotional_intensity:.2f}), "
                f"tone={s.current_tone}, curiosity={s.curiosity_level:.2f}, "
                f"engagement={s.engagement_level:.2f}, intent={s.interaction_intent}."
            )
            if include_topic_context:
                if s.active_topic:
                    lines.append(f"- Active topic in focus: {s.active_topic}")
                if s.pending_follow_up:
                    lines.append(f"- Relevant open thread (mention only if natural): {s.pending_follow_up}")
                if s.recent_observations:
                    lines.append("- Recent companion observations: " + " | ".join(s.recent_observations[-2:]))
                if proactive:
                    lines.append("- Only ask a follow-up question if clarification is needed or the topic naturally invites continuation.")

            if pattern_insights:
                lines.append("- Observed user patterns: " + "; ".join(pattern_insights))

            return "\n".join(lines)
