from dataclasses import dataclass, field
import json
from typing import Callable, Optional

from engine.tool_schemas import TOOL_SCHEMAS
from engine.tool_tiers import TIER_3, describe_tool_action, get_tool_tier, requires_approval


INSTANT_TOOLS = {
    "system_volume",
    "system_brightness",
    "media_control",
    "app_control",
    "window_control",
    "set_timer",
    "remember_fact",
}


@dataclass
class AgentStepRecord:
    step: int
    tool_name: str
    arguments: dict
    tier: int
    approved: bool
    output: str


@dataclass
class AgentResult:
    used_tools: bool
    response_text: str = ""
    steps: list = field(default_factory=list)
    cancelled: bool = False
    had_errors: bool = False
    hit_max_steps: bool = False


class AgentLoop:
    """
    Bounded Plan -> Act -> Observe -> Verify loop on the `tool` LLM route.
    """

    def __init__(
        self,
        llm_client,
        tool_router,
        tool_schemas: list = None,
        max_steps: int = 6,
    ):
        self.llm = llm_client
        self.tool_router = tool_router
        self.tool_schemas = tool_schemas if tool_schemas is not None else TOOL_SCHEMAS
        self.max_steps = max(1, int(max_steps))

    def run(
        self,
        user_input: str,
        system_prompt: str,
        history: list = None,
        on_step: Optional[Callable[[str], None]] = None,
        approval_callback: Optional[Callable[[str, dict, int, str], bool]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> AgentResult:
        def _is_cancelled() -> bool:
            return bool(cancel_check and cancel_check())

        def _emit(msg: str):
            if on_step:
                try:
                    on_step(msg)
                except Exception:
                    pass

        loop_messages = [{"role": "system", "content": system_prompt}]
        if history:
            loop_messages.extend(history[-6:])
        loop_messages.append({"role": "user", "content": user_input})

        records = []
        seen_signatures = set()
        had_errors = False
        hit_max_steps = False

        active_schemas = list(self.tool_schemas)
        mcp_mgr = getattr(self.tool_router, "mcp_manager", None)
        if mcp_mgr is not None and getattr(mcp_mgr, "servers", None):
            try:
                active_schemas.extend(mcp_mgr.refresh_tools())
            except Exception:
                pass

        for step_idx in range(1, self.max_steps + 1):
            if _is_cancelled():
                return AgentResult(
                    used_tools=bool(records),
                    response_text="Task cancelled.",
                    steps=records,
                    cancelled=True,
                    had_errors=had_errors,
                )

            _emit(
                f"Step {step_idx}/{self.max_steps}: Planning..."
                if step_idx == 1
                else f"Step {step_idx}/{self.max_steps}: Verifying & planning next action..."
            )

            tool_calls = self.llm.detect_tool_calls(loop_messages, active_schemas)
            if not tool_calls:
                break

            step_observations = []
            repeated_loop = False

            for call in tool_calls:
                if _is_cancelled():
                    return AgentResult(
                        used_tools=True,
                        response_text="Task cancelled.",
                        steps=records,
                        cancelled=True,
                        had_errors=had_errors,
                    )

                name = call.get("name", "")
                args = call.get("arguments", {}) or {}
                sig = (name, json.dumps(args, sort_keys=True, default=str))

                if sig in seen_signatures:
                    repeated_loop = True
                    obs = (
                        f"Loop guard: '{name}' was already called with identical arguments. "
                        "Choose a different action or finish."
                    )
                    step_observations.append(f"[{name}] {obs}")
                    continue

                seen_signatures.add(sig)
                if name.startswith("mcp__") and mcp_mgr is not None:
                    tier = mcp_mgr.get_tool_tier(name)
                    need_approval = tier >= 2
                else:
                    tier = get_tool_tier(name, args)
                    need_approval = requires_approval(name, args)
                approved = True

                if need_approval:
                    desc = describe_tool_action(name, args)
                    if approval_callback is not None:
                        _emit(f"Waiting for approval: {name}...")
                        approved = bool(approval_callback(name, args, tier, desc))
                    elif tier == TIER_3:
                        approved = False

                if not approved:
                    obs = f"Action '{name}' was denied or requires explicit user approval."
                    records.append(AgentStepRecord(step_idx, name, args, tier, False, obs))
                    step_observations.append(f"[{name}] {obs}")
                    continue

                _emit(f"Step {step_idx}/{self.max_steps}: Running {name}...")
                obs = self.tool_router.execute_tool_call(name, args)
                if self._looks_like_error(obs):
                    had_errors = True

                records.append(AgentStepRecord(step_idx, name, args, tier, True, obs))
                step_observations.append(f"[{name}] {obs}")

            obs_block = "\n".join(step_observations)
            loop_messages.append(
                {
                    "role": "assistant",
                    "content": "Executed tools:\n" + "\n".join(
                        f"- {c.get('name')}({json.dumps(c.get('arguments', {}), default=str)})"
                        for c in tool_calls
                    ),
                }
            )
            loop_messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Tool observations (step {step_idx}/{self.max_steps}):\n{obs_block}\n\n"
                        "Verify whether the user's request is now complete. "
                        "If more steps are required (or to recover from an error), call the next tool(s). "
                        "If complete, blocked by missing auth/denial, or no further tools are needed, "
                        "return NO tool calls."
                    ),
                }
            )

            if repeated_loop:
                break

            if step_idx == self.max_steps:
                hit_max_steps = True
        else:
            hit_max_steps = True

        if not records:
            return AgentResult(used_tools=False)

        raw_summary = "\n".join(f"- {r.tool_name}: {r.output}" for r in records)
        return AgentResult(
            used_tools=True,
            response_text=raw_summary,
            steps=records,
            cancelled=False,
            had_errors=had_errors,
            hit_max_steps=hit_max_steps,
        )

    @staticmethod
    def _looks_like_error(output: str) -> bool:
        low = (output or "").lower()
        return any(
            marker in low
            for marker in (
                "failed:",
                "error",
                "not found",
                "timed out",
                "auth required",
                "blocked unsafe",
                "unknown tool:",
            )
        )
