from datetime import datetime, timedelta, timezone
import os
import sys
import tempfile
import unittest

from PyQt6.QtWidgets import QApplication

from engine.tool_router import ToolRouter
from engine.tool_tiers import TIER_1, get_tool_tier
from services.scheduler_service import SchedulerService, compute_next_run
from ui.components.workspaces import WorkflowsWorkspace
from utils.memory_store import MemoryStore


_APP = QApplication.instance() or QApplication(sys.argv)


class TestStage5WorkflowsAndScheduler(unittest.TestCase):
    def test_workflow_persistence_and_runs_across_reload(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "mem.db")
            store = MemoryStore(db_path)
            nxt = compute_next_run("interval_minutes", "30")
            wid = store.create_workflow(
                "Morning Digest",
                "Weather -> Calendar -> Gmail",
                schedule_type="interval_minutes",
                schedule_value="30",
                next_run_at=nxt,
            )
            store.record_workflow_run(wid, "Morning Digest", status="completed", output_preview="All clear")

            reloaded = MemoryStore(db_path)
            wfs = reloaded.list_workflows()
            self.assertEqual(len(wfs), 1)
            self.assertEqual(wfs[0]["name"], "Morning Digest")
            runs = reloaded.list_workflow_runs()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["output_preview"], "All clear")

    def test_scheduler_tick_reminders_and_workflows(self):
        store = MemoryStore(":memory:")
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
        past = (now - timedelta(minutes=5)).isoformat()
        future = (now + timedelta(minutes=15)).isoformat()

        r1 = store.create_reminder("Stand up and stretch", past, recurrence="once")
        r2 = store.create_reminder("Daily water check", past, recurrence="daily")
        store.create_reminder("Future task", future, recurrence="once")

        w_due = store.create_workflow(
            "Hourly Check",
            "Check git status",
            schedule_type="interval_minutes",
            schedule_value="60",
            next_run_at=past,
        )

        sched = SchedulerService(store)
        due = sched.tick(now=now)
        self.assertEqual(len(due["due_reminders"]), 2)
        self.assertEqual(len(due["due_workflows"]), 1)
        self.assertEqual(due["due_workflows"][0]["id"], w_due)

        # Once reminder is fired; daily reminder advanced by 1 day; future reminder remains active
        active = {r["id"]: r for r in store.list_reminders(include_fired=False)}
        self.assertNotIn(r1, active)
        self.assertIn(r2, active)
        self.assertTrue(active[r2]["remind_at"].startswith("2026-12-21"))

    def test_schedule_reminder_tool_and_workspace_ui(self):
        self.assertEqual(get_tool_tier("schedule_reminder"), TIER_1)
        store = MemoryStore(":memory:")
        router = ToolRouter(app_index={}, memory_store=store)
        out = router.execute_tool_call(
            "schedule_reminder",
            {"message": "Call Alex", "when": "in 45 minutes", "recurrence": "once"},
        )
        self.assertIn("Reminder scheduled", out)
        self.assertEqual(len(store.list_reminders()), 1)

        ws = WorkflowsWorkspace(store)
        ws._use_template("Inbox Triage", "List unread -> Draft")
        self.assertEqual(len(store.list_workflows()), 1)
        wid = store.list_workflows()[0]["id"]
        ws._delete_workflow({"id": wid}, 0)
        self.assertEqual(len(store.list_workflows()), 0)


if __name__ == "__main__":
    unittest.main()
