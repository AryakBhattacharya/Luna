from googleapiclient.discovery import build
from services.google_auth import get_credentials
from utils.cache_manager import get_cache, make_cache_key
from utils.logger import get_logger

_log = get_logger("google.tasks")
_TASKS_CACHE_TTL = 120


class GoogleTasksService:

    def __init__(self):
        creds = get_credentials()
        self.service = build("tasks", "v1", credentials=creds)

    def list_tasks(self, max_results: int = 10) -> str:
        cache = get_cache()
        cache_key = make_cache_key("list_tasks", int(max_results))
        cached = cache.get("google_tasks", cache_key)
        if isinstance(cached, str):
            return cached
        try:
            res = self.service.tasks().list(
                tasklist="@default",
                showCompleted=False,
                maxResults=int(max_results),
            ).execute()
            items = res.get("items", [])
            if not items:
                out = "You have no pending tasks."
                cache.set("google_tasks", cache_key, out, ttl_seconds=_TASKS_CACHE_TTL)
                return out
            out = "Tasks:\n" + "\n".join(f"- {t.get('title', 'Untitled')}" for t in items)
            cache.set("google_tasks", cache_key, out, ttl_seconds=_TASKS_CACHE_TTL)
            return out
        except Exception as e:
            _log.warning("Failed to list tasks: %s", e)
            return f"Failed to list tasks: {str(e)}"

    def add_task(self, title: str, notes: str = "") -> str:
        try:
            body = {"title": title}
            if notes:
                body["notes"] = notes
            self.service.tasks().insert(tasklist="@default", body=body).execute()
            get_cache().invalidate("google_tasks")
            return f"Added task: '{title}'."
        except Exception as e:
            _log.warning("Failed to add task: %s", e)
            return f"Failed to add task: {str(e)}"

    def complete_task(self, query: str) -> str:
        try:
            res = self.service.tasks().list(tasklist="@default", showCompleted=False, maxResults=20).execute()
            items = res.get("items", [])
            q = query.lower()
            for t in items:
                if q in (t.get("title") or "").lower():
                    t["status"] = "completed"
                    self.service.tasks().update(tasklist="@default", task=t["id"], body=t).execute()
                    get_cache().invalidate("google_tasks")
                    return f"Marked task '{t['title']}' as completed."
            return f"No pending task matching '{query}' found."
        except Exception as e:
            _log.warning("Failed to complete task: %s", e)
            return f"Failed to complete task: {str(e)}"

    def update_task(self, query: str, new_title: str = None, new_notes: str = None) -> str:
        try:
            res = self.service.tasks().list(tasklist="@default", showCompleted=False, maxResults=20).execute()
            items = res.get("items", [])
            q = query.lower()
            for t in items:
                if q in (t.get("title") or "").lower():
                    if new_title:
                        t["title"] = new_title
                    if new_notes is not None:
                        t["notes"] = new_notes
                    self.service.tasks().update(tasklist="@default", task=t["id"], body=t).execute()
                    get_cache().invalidate("google_tasks")
                    return f"Updated task '{t['title']}'."
            return f"No pending task matching '{query}' found."
        except Exception as e:
            _log.warning("Failed to update task: %s", e)
            return f"Failed to update task: {str(e)}"
