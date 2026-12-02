import os
import subprocess
import tempfile
import dateparser

from engine.tools.system_control import SystemControl
from engine.tools.timer_tool import TimerTool
from services.google_calendar import GoogleCalendarService
from services.google_drive import GoogleDriveService
from services.google_gmail import GoogleGmailService
from services.google_tasks import GoogleTasksService


class ToolRouter:
    """
    Executes structured LLM tool calls (and multi-step tool sequences).
    """

    def __init__(self, app_index, memory_store=None, llm_client=None):
        self.app_index = app_index
        self.memory_store = memory_store
        self.llm_client = llm_client

    def execute_many(self, tool_calls: list) -> list:
        results = []
        for call in tool_calls:
            name = call.get("name", "")
            args = call.get("arguments", {}) or {}
            results.append(self.execute_tool_call(name, args))
        return results

    def execute_tool_call(self, name: str, args: dict) -> str:
        try:
            if name == "system_volume":
                action = args.get("action", "up")
                if action == "set" and "level" in args:
                    return SystemControl.volume_set(args["level"])
                if action == "up":
                    return SystemControl.volume_up()
                if action == "down":
                    return SystemControl.volume_down()
                if action == "mute":
                    return SystemControl.volume_mute()

            elif name == "system_brightness":
                return SystemControl.set_brightness(args.get("level", 50))

            elif name == "media_control":
                return SystemControl.media_control(args.get("action", "play_pause"))

            elif name == "system_power":
                return SystemControl.power_action(args.get("action", "lock"))

            elif name == "system_toggle":
                target = args.get("target", "wifi")
                state = args.get("state", "settings")
                if target == "wifi":
                    if state == "on":
                        return SystemControl.wifi_on()
                    if state == "off":
                        return SystemControl.wifi_off()
                    return SystemControl.wifi_settings()
                if target == "bluetooth":
                    return SystemControl.bluetooth_settings()
                if target == "airplane":
                    return SystemControl.airplane_mode()

            elif name == "app_control":
                action = args.get("action", "open")
                app_name = (args.get("app_name") or "").strip()
                if action == "close":
                    return SystemControl.close_app(app_name)
                if action == "focus":
                    return SystemControl.window_action("focus", app_name)
                return self._open_app(app_name)

            elif name == "window_control":
                return SystemControl.window_action(args.get("action", "list"), args.get("title", ""))

            elif name == "clipboard":
                if args.get("action") == "write":
                    return SystemControl.clipboard_write(args.get("text", ""))
                return SystemControl.clipboard_read()

            elif name == "take_screenshot":
                return SystemControl.take_screenshot(args.get("save_path", ""))

            elif name == "analyze_screen":
                if self.llm_client is None:
                    return "Screen analysis requires an LLM client."
                tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
                tmp_path = tmp.name
                tmp.close()
                try:
                    res = SystemControl.take_screenshot(tmp_path)
                    if not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
                        return res
                    prompt = args.get("prompt", "Describe what is currently on my screen.")
                    return self.llm_client.analyze_image(tmp_path, prompt)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)

            elif name == "file_search":
                return SystemControl.search_files(args.get("query", ""), args.get("directory", ""))

            elif name == "set_timer":
                return TimerTool.start_timer(args.get("seconds", 60), args.get("label", "Timer"))

            elif name == "web_search":
                return SystemControl.web_search(args.get("query", ""), args.get("open_browser", False))

            elif name == "get_system_info":
                return SystemControl.get_system_info()

            elif name == "daily_briefing":
                return self._daily_briefing()

            elif name == "calendar_create_event":
                cal = GoogleCalendarService()
                dt_str = args.get("start_time_iso")
                parsed_time = dateparser.parse(
                    dt_str,
                    settings={"PREFER_DATES_FROM": "future", "RETURN_AS_TIMEZONE_AWARE": True},
                ) if dt_str else None
                return cal.create_event(
                    title=args.get("title", "New Event"),
                    start_time=parsed_time,
                    duration_minutes=args.get("duration_minutes", 60),
                )

            elif name == "calendar_list_events":
                cal = GoogleCalendarService()
                return cal.list_events(
                    days_ahead=args.get("days_ahead", 7),
                    max_results=args.get("max_results", 10),
                )

            elif name == "calendar_delete_event":
                cal = GoogleCalendarService()
                return cal.delete_event(args.get("query", ""))

            elif name == "drive_upload_file":
                drive = GoogleDriveService()
                return drive.upload_file(args.get("file_path", ""))

            elif name == "drive_search_files":
                drive = GoogleDriveService()
                return drive.search_files(args.get("query", ""), args.get("max_results", 10))

            elif name == "drive_download_file":
                drive = GoogleDriveService()
                return drive.download_file(args.get("file_name", ""), args.get("destination_dir", ""))

            elif name == "gmail_list_emails":
                gmail = GoogleGmailService()
                return gmail.list_emails(args.get("query", "is:unread"), args.get("max_results", 5))

            elif name == "gmail_send_email":
                gmail = GoogleGmailService()
                return gmail.send_email(args.get("to", ""), args.get("subject", ""), args.get("body", ""))

            elif name == "tasks_list":
                tasks = GoogleTasksService()
                return tasks.list_tasks(args.get("max_results", 10))

            elif name == "tasks_add":
                tasks = GoogleTasksService()
                return tasks.add_task(args.get("title", ""), args.get("notes", ""))

            elif name == "tasks_complete":
                tasks = GoogleTasksService()
                return tasks.complete_task(args.get("query", ""))

            elif name == "remember_fact":
                if self.memory_store is None:
                    return "Memory store is not initialized."
                key = args.get("key", "")
                value = args.get("value", "")
                self.memory_store.set_fact(key, value)
                return f"Remembered: {key} = {value}."

            return f"Unknown tool: {name}"
        except Exception as e:
            return f"Tool '{name}' failed: {str(e)}"

    def _open_app(self, app_name: str) -> str:
        target = app_name.lower().strip()
        for name, path in self.app_index.items():
            if target in name:
                os.startfile(path)
                return f"Opening {name}."

        for candidate in (target, f"{target}.exe"):
            try:
                subprocess.Popen(candidate)
                return f"Opening {app_name}."
            except Exception:
                pass

        windows_uri = {
            "settings": "ms-settings:",
            "camera": "microsoft.windows.camera:",
            "clock": "ms-clock:",
        }
        if target in windows_uri:
            os.system(f"start {windows_uri[target]}")
            return f"Opening {app_name}."

        return f"I couldn't find '{app_name}' installed."

    def _daily_briefing(self) -> str:
        sections = []
        try:
            sections.append("Weather: " + SystemControl.web_search("weather"))
        except Exception:
            pass
        if os.path.exists("services/token.pickle"):
            try:
                sections.append(GoogleCalendarService().list_events(days_ahead=1, max_results=5))
            except Exception as e:
                sections.append(f"Calendar unavailable: {e}")
            try:
                sections.append(GoogleGmailService().list_emails(query="is:unread", max_results=5))
            except Exception as e:
                sections.append(f"Gmail unavailable: {e}")
            try:
                sections.append(GoogleTasksService().list_tasks(max_results=5))
            except Exception as e:
                sections.append(f"Tasks unavailable: {e}")
        else:
            sections.append("Google Workspace not signed in yet (no token.pickle).")
        return "\n\n".join(sections)
