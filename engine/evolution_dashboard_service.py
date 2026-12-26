from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from utils.paths import app_data_path
from utils.pattern_memory import PatternMemory
from utils.state_manager import StateManager


@dataclass
class DerivedAttribute:
    key: str
    name: str
    score: Optional[float]  # 0..100 or None when insufficient data
    grade: str
    description: str
    delta: Optional[float] = None
    sufficient_data: bool = True


@dataclass
class EvolutionDashboardSnapshot:
    attributes: List[DerivedAttribute]
    evolution_state: Dict[str, Any]
    pattern_memory: Dict[str, Any]
    dynamic_state: Dict[str, Any]
    relationship_stage: str
    stage_criteria: str
    total_interactions: int
    total_sessions: int
    total_facts: int
    total_evidence: int
    recent_events: List[Dict[str, Any]] = field(default_factory=list)
    history_series: List[Dict[str, Any]] = field(default_factory=list)


def _grade_for(score: Optional[float]) -> str:
    if score is None:
        return "—"
    if score >= 85:
        return "S"
    if score >= 70:
        return "A"
    if score >= 55:
        return "B"
    if score >= 40:
        return "C"
    return "D"


class EvolutionDashboardService:
    """
    Read-only backend data-access layer for the Luna Evolution Dashboard.
    Aggregates real persisted data from StateManager, PatternMemory,
    DynamicStateManager, EventLogger, and MemoryStore without mutating state.
    """

    def __init__(self, conversation_manager=None):
        self.cm = conversation_manager

    def _load_events(self, limit: int = 200) -> List[Dict[str, Any]]:
        if self.cm is not None and hasattr(self.cm, "event_logger"):
            path = self.cm.event_logger.log_path
        else:
            path = str(app_data_path("core/state/interaction_log.json"))

        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data[-limit:]
        except Exception:
            pass
        return []

    def get_snapshot(self) -> EvolutionDashboardSnapshot:
        evo = dict(self.cm.state) if self.cm is not None else StateManager.load_state()
        pat = dict(self.cm.pattern_memory) if self.cm is not None else PatternMemory.load()
        dyn = self.cm.dynamic_state_manager.snapshot() if self.cm is not None else {}

        events = self._load_events(limit=250)
        conv_events = [
            e for e in events
            if isinstance(e, dict) and e.get("interaction_type") in ("conversation", "tool_execution")
        ]
        total_interactions = max(len(conv_events), int(pat.get("conversation_count", 0)))

        total_sessions = 0
        total_facts = 0
        total_evidence = 0
        if self.cm is not None and getattr(self.cm, "memory_store", None) is not None:
            ms = self.cm.memory_store
            try:
                total_sessions = len(ms.list_sessions(limit=500))
                total_facts = len(ms.get_all_facts())
                if hasattr(ms, "list_memory_evidence"):
                    total_evidence = len(ms.list_memory_evidence(limit=500))
            except Exception:
                pass

        has_min_data = total_interactions >= 2 or total_facts >= 1

        trust = float(evo.get("trust_level", 0.5))
        dominance = float(evo.get("dominance_level", 0.35))
        resistance = float(evo.get("recent_resistance_level", 0.2))
        dir_success = float(evo.get("directive_success_rate", 0.5))
        pat_conf = float(evo.get("pattern_confidence_global", 0.3))
        warmth_rec = float(evo.get("warmth_recovery_rate", 0.6))
        insight_rec = float(evo.get("insight_receptiveness", 0.6))
        proactive_on = bool(evo.get("proactivity_enabled", False))

        curiosity_dyn = float(dyn.get("curiosity_level", 0.5))
        engagement_dyn = float(dyn.get("engagement_level", 0.55))
        proactive_elig = bool(dyn.get("proactivity_eligibility", False))

        insight_acc = int(pat.get("insight_acceptance", 0))
        dir_follow = int(pat.get("directive_follow_through", 0))
        conv_count = int(pat.get("conversation_count", 0))

        # Error-free interaction ratio from actual event log
        if conv_events:
            clean_count = sum(1 for e in conv_events if not e.get("misjudgment_occurred"))
            reliability_ratio = clean_count / float(len(conv_events))
        else:
            reliability_ratio = 0.5

        def _make_attr(key: str, name: str, raw_01: float, desc: str) -> DerivedAttribute:
            if not has_min_data:
                return DerivedAttribute(
                    key=key,
                    name=name,
                    score=None,
                    grade="—",
                    description=desc,
                    delta=None,
                    sufficient_data=False,
                )
            score = round(max(0.0, min(100.0, raw_01 * 100.0)), 1)
            return DerivedAttribute(
                key=key,
                name=name,
                score=score,
                grade=_grade_for(score),
                description=desc,
                delta=None,
                sufficient_data=True,
            )

        evidence_factor = min(1.0, total_evidence / 20.0) if total_evidence else 0.0
        insight_factor = min(1.0, insight_acc / 10.0) if insight_acc else 0.0
        follow_factor = min(1.0, dir_follow / 10.0) if dir_follow else 0.0
        fact_factor = min(1.0, (total_facts + total_evidence) / 25.0)

        attributes = [
            _make_attr(
                "intelligence",
                "Intelligence",
                0.45 * dir_success + 0.30 * pat_conf + 0.25 * reliability_ratio,
                "Reasoning reliability, directive accuracy, and pattern confidence.",
            ),
            _make_attr(
                "emotional_depth",
                "Emotional Depth",
                0.40 * trust + 0.30 * warmth_rec + 0.15 * insight_factor + 0.15 * evidence_factor,
                "Relational trust, warmth recovery, and emotional attunement.",
            ),
            _make_attr(
                "assertiveness",
                "Assertiveness",
                0.50 * dominance + 0.30 * dir_success + 0.20 * follow_factor,
                "Measured confidence, independent stance, and directive clarity.",
            ),
            _make_attr(
                "curiosity",
                "Curiosity",
                0.45 * curiosity_dyn + 0.30 * engagement_dyn + 0.25 * fact_factor,
                "Exploratory questioning and active discovery of user context.",
            ),
            _make_attr(
                "proactivity",
                "Proactivity",
                (0.45 if proactive_on else 0.15) + (0.20 if proactive_elig else 0.0) + 0.20 * trust + 0.15 * dir_success,
                "Readiness to initiate relevant follow-ups without intruding.",
            ),
            _make_attr(
                "adaptability",
                "Adaptability",
                0.35 * warmth_rec + 0.30 * (1.0 - resistance) + 0.20 * insight_rec + 0.15 * insight_factor,
                "Flexibility under user resistance and responsiveness to feedback.",
            ),
        ]

        # Transparent stage criteria
        if proactive_on and trust > 0.60 and dir_success > 0.65:
            stage = "Proactive Partner"
            criteria = "Proactivity unlocked (trust > 0.60 and directive success > 0.65)."
        elif conv_count >= 15 and trust >= 0.55 and dir_success >= 0.50:
            stage = "Attuned Companion"
            criteria = "15+ conversations with high trust (>= 0.55) and reliable guidance."
        elif conv_count >= 5 and trust >= 0.35:
            stage = "Developing Rapport"
            criteria = "5+ conversations with growing trust (>= 0.35)."
        else:
            stage = "Initial Calibration"
            criteria = "Early interactions (< 5 conversations or trust < 0.35)."

        # Build historical series from recent interaction events (max 24 points)
        history_series = []
        for idx, ev in enumerate(conv_events[-24:], start=1):
            is_completed = (
                bool(ev["interaction_completed"])
                if "interaction_completed" in ev
                else bool(ev.get("action_completed", False))
            )
            ev_status = ev.get("status") or ("completed" if is_completed else "incomplete")
            history_series.append({
                "index": idx,
                "timestamp": str(ev.get("timestamp", ""))[:19],
                "type": ev.get("interaction_type", "conversation"),
                "resistance": float(ev.get("user_resistance_level", 0.2)),
                "completed": is_completed,
                "status": ev_status,
                "directive": bool(ev.get("directive_given", False)),
            })

        recent_events = list(reversed(conv_events[-10:]))

        return EvolutionDashboardSnapshot(
            attributes=attributes,
            evolution_state=evo,
            pattern_memory=pat,
            dynamic_state=dyn,
            relationship_stage=stage,
            stage_criteria=criteria,
            total_interactions=total_interactions,
            total_sessions=total_sessions,
            total_facts=total_facts,
            total_evidence=total_evidence,
            recent_events=recent_events,
            history_series=history_series,
        )
