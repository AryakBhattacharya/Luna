"""Lightweight SQLite-backed scheduler for workflows and reminders (zero external dependencies)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from utils.memory_store import MemoryStore


def compute_next_run(
    schedule_type: str,
    schedule_value: str,
    now: Optional[datetime] = None,
) -> str:
    """Compute next ISO-8601 UTC timestamp for 'interval_minutes' or 'daily_at' (HH:MM)."""
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    stype = (schedule_type or "manual").strip().lower()
    sval = (schedule_value or "").strip()

    if stype == "interval_minutes":
        try:
            mins = max(1, int(sval))
        except ValueError:
            mins = 60
        return (ref + timedelta(minutes=mins)).isoformat()

    if stype == "daily_at":
        try:
            hh, mm = [int(x) for x in sval.split(":", 1)]
            hh = max(0, min(23, hh))
            mm = max(0, min(59, mm))
        except Exception:
            hh, mm = 9, 0
        local_now = ref.astimezone()
        candidate = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= local_now:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc).isoformat()

    return ""


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


class SchedulerService:
    """Evaluates due reminders and scheduled workflows against MemoryStore."""

    def __init__(self, memory_store: MemoryStore):
        self.memory_store = memory_store

    def tick(self, now: Optional[datetime] = None) -> Dict[str, List[dict]]:
        ref = now or datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        else:
            ref = ref.astimezone(timezone.utc)

        due_reminders: List[dict] = []
        for rem in self.memory_store.list_reminders(include_fired=False):
            dt = _parse_iso(rem.get("remind_at", ""))
            if dt is not None and dt <= ref:
                due_reminders.append(rem)
                rec = (rem.get("recurrence") or "once").lower().strip()
                if rec == "daily":
                    next_dt = (dt + timedelta(days=1)).isoformat()
                    self.memory_store.mark_reminder_fired(rem["id"], next_remind_at=next_dt)
                elif rec == "weekly":
                    next_dt = (dt + timedelta(days=7)).isoformat()
                    self.memory_store.mark_reminder_fired(rem["id"], next_remind_at=next_dt)
                else:
                    self.memory_store.mark_reminder_fired(rem["id"])

        due_workflows: List[dict] = []
        for wf in self.memory_store.list_workflows():
            if not wf.get("enabled") or wf.get("schedule_type") in ("", "manual"):
                continue
            dt = _parse_iso(wf.get("next_run_at", ""))
            if dt is not None and dt <= ref:
                due_workflows.append(wf)
                nxt = compute_next_run(wf["schedule_type"], wf.get("schedule_value", ""), now=ref)
                self.memory_store.update_workflow_run_times(wf["id"], ref.isoformat(), nxt)

        return {"due_reminders": due_reminders, "due_workflows": due_workflows}
