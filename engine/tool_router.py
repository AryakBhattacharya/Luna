import os
import re
import subprocess
import tempfile
import dateparser

from engine.tools.system_control import SystemControl
from engine.tools.timer_tool import TimerTool
from engine.tools.workspace_tools import WorkspaceTools
from services.google_auth import GoogleAuthError, is_connected
from services.google_calendar import GoogleCalendarService
from services.google_drive import GoogleDriveService
from services.google_gmail import GoogleGmailService
from services.google_tasks import GoogleTasksService


class ToolRouter:
    """
    Executes structured LLM tool calls (and multi-step tool sequences).
    """

    def __init__(self, app_index, memory_store=None, llm_client=None, mcp_manager=None):
        self.app_index = app_index
        self.memory_store = memory_store
        self.llm_client = llm_client
        self.mcp_manager = mcp_manager
        self.last_extracted_media: dict | None = None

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
                return SystemControl.web_search(args.get("query", ""))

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

            elif name == "file_read":
                return WorkspaceTools.file_read(
                    args.get("path", ""),
                    args.get("max_chars", 8000),
                    start_line=args.get("start_line"),
                    end_line=args.get("end_line"),
                )

            elif name == "file_edit":
                return WorkspaceTools.file_edit(
                    args.get("path", ""),
                    args.get("target", ""),
                    args.get("replacement", ""),
                    replace_all=bool(args.get("replace_all", False)),
                )

            elif name == "grep_search":
                return WorkspaceTools.grep_search(
                    args.get("pattern", ""),
                    directory=args.get("directory", "."),
                    file_pattern=args.get("file_pattern", "*"),
                    max_results=args.get("max_results", 40),
                    case_sensitive=bool(args.get("case_sensitive", False)),
                )

            elif name == "file_write":
                return WorkspaceTools.file_write(
                    args.get("path", ""),
                    args.get("content", ""),
                    args.get("append", False),
                )

            elif name == "file_list":
                return WorkspaceTools.file_list(args.get("directory", "."), args.get("pattern", "*"))

            elif name == "file_organize":
                return WorkspaceTools.file_organize(args.get("directory", "."), args.get("dry_run", False))

            elif name == "file_delete":
                return WorkspaceTools.file_delete(args.get("path", ""))

            elif name == "run_shell":
                return WorkspaceTools.run_shell(
                    args.get("command", ""),
                    args.get("working_dir", "."),
                    args.get("timeout_seconds", 15),
                )

            elif name == "calendar_update_event":
                cal = GoogleCalendarService()
                dt_str = args.get("new_start_time_iso")
                parsed_time = dateparser.parse(
                    dt_str,
                    settings={"PREFER_DATES_FROM": "future", "RETURN_AS_TIMEZONE_AWARE": True},
                ) if dt_str else None
                return cal.update_event(
                    query=args.get("query", ""),
                    new_title=args.get("new_title"),
                    new_start_time=parsed_time,
                    new_duration_minutes=args.get("new_duration_minutes"),
                )

            elif name == "gmail_create_draft":
                gmail = GoogleGmailService()
                return gmail.create_draft(args.get("to", ""), args.get("subject", ""), args.get("body", ""))

            elif name == "tasks_update":
                tasks = GoogleTasksService()
                return tasks.update_task(
                    args.get("query", ""),
                    new_title=args.get("new_title"),
                    new_notes=args.get("new_notes"),
                )

            elif name == "download_media":
                return self._download_media(
                    url=args.get("url", ""),
                    format_key=args.get("format_key", "best_mp4"),
                    cookies_browser=args.get("cookies_browser", "None"),
                )

            elif name == "knowledge_search":
                if self.memory_store is None:
                    return "Knowledge store is not initialized."
                from services.knowledge_index import KnowledgeRetriever

                retriever = KnowledgeRetriever(self.memory_store)
                hits = retriever.search(
                    query=args.get("query", ""),
                    scope=args.get("scope", "all"),
                    top_k=args.get("max_results", 5),
                )
                return KnowledgeRetriever.format_hits(hits)

            elif name == "schedule_reminder":
                if self.memory_store is None:
                    return "Memory store is not initialized."
                msg = (args.get("message") or "").strip()
                when_str = (args.get("when") or "").strip()
                rec = (args.get("recurrence") or "once").strip().lower()
                if not msg or not when_str:
                    return "Both 'message' and 'when' are required to schedule a reminder."
                parsed = dateparser.parse(
                    when_str,
                    settings={"PREFER_DATES_FROM": "future", "RETURN_AS_TIMEZONE_AWARE": True},
                )
                if parsed is None:
                    return f"Could not understand reminder time: '{when_str}'."
                from datetime import timezone as _tz
                remind_iso = parsed.astimezone(_tz.utc).isoformat()
                self.memory_store.create_reminder(msg, remind_iso, recurrence=rec)
                local_str = parsed.astimezone().strftime("%Y-%m-%d %H:%M")
                return f"Reminder scheduled ({rec}) for {local_str}: {msg}"

            elif name == "web_fetch":
                from services.web_research import fetch_web_page

                res = fetch_web_page(
                    args.get("url", ""),
                    max_chars=int(args.get("max_chars", 8000) or 8000),
                )
                if res.error:
                    return f"Failed to fetch {res.url}: {res.error}"
                return f"Title: {res.title}\nURL: {res.url}\n\n{res.text}"

            elif name == "analyze_data":
                from services.data_analyzer import analyze_tabular_file
                from pathlib import Path as _Path

                res = analyze_tabular_file(
                    path=args.get("path", ""),
                    operation=args.get("operation", "summary"),
                    group_by=args.get("group_by", ""),
                    value_col=args.get("value_col", ""),
                    chart_type=args.get("chart_type", "bar"),
                    chart_x=args.get("chart_x", ""),
                    chart_y=args.get("chart_y", ""),
                )
                if not res.success:
                    return f"Data analysis error: {res.error}"
                if res.chart_path:
                    uri = _Path(res.chart_path).as_uri()
                    return f"{res.summary_text}\n\n![Chart]({uri})"
                return res.summary_text

            elif name.startswith("mcp__"):
                if self.mcp_manager is None:
                    return "MCP manager is not initialized."
                return self.mcp_manager.call_tool(name, args)

            return f"Unknown tool: {name}"
        except GoogleAuthError as e:
            return f"Google Workspace auth required: {str(e)}"
        except Exception as e:
            return f"Tool '{name}' failed: {str(e)}"

    def _open_app(self, app_name: str) -> str:
        raw_target = (app_name or "").strip().rstrip(".!?")
        target = raw_target.lower()
        if not target:
            return "Please specify which application to open."

        aliases = {
            "vs code": "visual studio code",
            "vscode": "visual studio code",
            "code": "visual studio code",
            "edge": "microsoft edge",
            "web browser": "browser",
            "calc": "calculator",
        }
        target = aliases.get(target, target)

        if target == "browser":
            for b in ("brave", "google chrome", "chrome", "microsoft edge", "firefox"):
                for name, path in self.app_index.items():
                    if b in name:
                        os.startfile(path)
                        return f"Opening {name}."
            os.startfile("https://www.google.com")
            return "Opening your default browser."

        # 1. Exact Start Menu match, then substring match
        if target in self.app_index:
            os.startfile(self.app_index[target])
            return f"Opening {target}."
        for name, path in self.app_index.items():
            if target in name:
                os.startfile(path)
                return f"Opening {name}."

        # 2. Direct executable / PATH launch
        for candidate in (target, f"{target}.exe"):
            try:
                subprocess.Popen(candidate)
                return f"Opening {raw_target}."
            except Exception:
                pass

        # 3. Windows App Paths registry lookup
        if os.name == "nt":
            try:
                import winreg
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    sub = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{target}.exe"
                    try:
                        with winreg.OpenKey(hive, sub) as k:
                            exe_path, _ = winreg.QueryValueEx(k, "")
                            if exe_path and os.path.exists(exe_path.strip('"')):
                                os.startfile(exe_path.strip('"'))
                                return f"Opening {raw_target}."
                    except FileNotFoundError:
                        continue
            except Exception:
                pass

        # 4. Known Windows / Store URI schemes
        windows_uri = {
            "settings": "ms-settings:",
            "camera": "microsoft.windows.camera:",
            "clock": "ms-clock:",
            "calculator": "calculator:",
            "store": "ms-windows-store:",
            "spotify": "spotify:",
            "whatsapp": "whatsapp:",
            "telegram": "tg:",
            "steam": "steam:",
        }
        if target in windows_uri:
            try:
                os.startfile(windows_uri[target])
                return f"Opening {raw_target}."
            except Exception:
                pass

        # 5. Windows Store / UWP AppsFolder lookup via Get-StartApps
        if os.name == "nt":
            try:
                ps_cmd = (
                    f"$a = Get-StartApps | Where-Object {{ $_.Name -like '*{target}*' }} | "
                    f"Select-Object -First 1 -ExpandProperty AppID; "
                    f"if ($a) {{ Write-Output $a }}"
                )
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                app_id = (res.stdout or "").strip().splitlines()[0] if (res.stdout or "").strip() else ""
                if app_id:
                    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
                    return f"Opening {raw_target}."
            except Exception:
                pass

        return f"I couldn't find '{raw_target}' installed."

    def _daily_briefing(self) -> str:
        sections = []
        try:
            sections.append("Weather: " + SystemControl.web_search("weather"))
        except Exception:
            pass
        if is_connected():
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
            sections.append(
                "Google Workspace not connected. Open Settings -> Google Account and click 'Sign in with Google'."
            )
        return "\n\n".join(sections)

    def _download_media(self, url: str = "", format_key: str = "best_mp4", cookies_browser: str = "None") -> str:
        from services.media_downloader import default_download_dir, extract_media_items

        candidate = (url or "").strip()
        if not candidate or candidate.lower() in ("clipboard", "last copied link", "copied link") or not re.search(
            r"(https?://|\.[a-z]{2,}/)", candidate, re.IGNORECASE
        ):
            clip = SystemControl.clipboard_read()
            if not clip or clip == "Clipboard is empty.":
                return "Your clipboard is empty, and no media URL was provided."
            m = re.search(r"https?://[^\s<>\"']+", clip)
            candidate = m.group(0) if m else clip.strip()

        if not re.search(r"(https?://|\.[a-z]{2,}/)", candidate, re.IGNORECASE):
            return f"No valid URL found in clipboard (clipboard had: {candidate[:120]})."

        output_dir = default_download_dir()
        effective_browser = (cookies_browser or "").strip()
        try:
            from PyQt6.QtCore import QSettings

            settings = QSettings("Luna", "MediaDownloader")
            saved_dir = settings.value("output_dir", "", type=str)
            if saved_dir:
                output_dir = saved_dir
            if effective_browser and effective_browser.lower() != "none":
                settings.setValue("cookies_browser", effective_browser.capitalize())
            else:
                effective_browser = settings.value("cookies_browser", "None", type=str) or "None"
        except Exception:
            effective_browser = effective_browser or "None"

        self.last_extracted_media = None
        res = extract_media_items(
            candidate,
            cookies_browser=effective_browser,
        )
        if not res.success or not res.items:
            return f"Failed to extract {res.platform} media from {res.resolved_url or candidate}: {res.error}"

        self.last_extracted_media = {
            "platform": res.platform,
            "title": res.title,
            "resolved_url": res.resolved_url,
            "output_dir": output_dir,
            "items": [
                {
                    "url": it.url,
                    "is_video": it.is_video,
                    "media_type": it.media_type,
                    "thumb_url": it.thumb_url,
                    "index": it.index,
                    "media_id": it.media_id,
                    "mime_type": it.mime_type,
                    "extension": it.extension,
                    "width": it.width,
                    "height": it.height,
                    "duration": it.duration,
                    "resolution": it.resolution,
                    "source_platform": it.source_platform,
                    "post_id": it.post_id,
                }
                for it in res.items
            ],
        }
        n_img = sum(1 for it in res.items if not it.is_video)
        n_vid = sum(1 for it in res.items if it.is_video)
        return (
            f"Extracted {len(res.items)} item(s) from {res.platform}"
            + (f" ({res.title})" if res.title else "")
            + f" [{n_img} image(s), {n_vid} video(s)]. Ready for preview and download in chat."
        )
