import threading
from PyQt6.QtCore import QThread, pyqtSignal


class _AgentWorkerMixin:
    """Shared cancellation and thread-safe UI approval gate helpers for workers."""

    def _init_agent_controls(self):
        self._cancelled = False
        self._approval_event = threading.Event()
        self._approval_result = False

    def cancel(self):
        self._cancelled = True
        self._approval_result = False
        self._approval_event.set()

    def is_cancelled(self) -> bool:
        return self._cancelled

    def provide_approval(self, approved: bool):
        self._approval_result = bool(approved)
        self._approval_event.set()

    def _request_approval(self, tool_name: str, args: dict, tier: int, description: str) -> bool:
        if self._cancelled:
            return False
        self._approval_event.clear()
        self._approval_result = False
        self.approval_requested.emit(tool_name, args or {}, tier, description)
        while not self._approval_event.wait(timeout=0.15):
            if self._cancelled or self.isInterruptionRequested():
                return False
        return bool(self._approval_result) and not self._cancelled


class Worker(QThread, _AgentWorkerMixin):
    finished = pyqtSignal(object)
    step_updated = pyqtSignal(str)
    approval_requested = pyqtSignal(str, dict, int, str)

    def __init__(self, controller, text, attachment_path=None):
        super().__init__()
        self._init_agent_controls()
        self.controller = controller
        self.text = text
        self.attachment_path = attachment_path

    def run(self):
        response = self.controller.process_text(
            self.text,
            attachment_path=self.attachment_path,
            on_step=self.step_updated.emit,
            approval_callback=self._request_approval,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(response)


class VoiceWorker(QThread, _AgentWorkerMixin):
    user_text_ready = pyqtSignal(str)
    chunk_received = pyqtSignal(str)
    speaking_started = pyqtSignal()
    step_updated = pyqtSignal(str)
    approval_requested = pyqtSignal(str, dict, int, str)
    finished = pyqtSignal(object, object)

    def __init__(self, controller, attachment_path=None):
        super().__init__()
        self._init_agent_controls()
        self.controller = controller
        self.attachment_path = attachment_path

    def run(self):
        text, response = self.controller.process_voice(
            on_user_text=self.user_text_ready.emit,
            on_chunk=self.chunk_received.emit,
            on_speaking=self.speaking_started.emit,
            attachment_path=self.attachment_path,
            on_step=self.step_updated.emit,
            approval_callback=self._request_approval,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(text, response)


class GoogleAuthWorker(QThread):
    finished = pyqtSignal(dict)

    def run(self):
        from services.google_auth import sign_in_interactive
        status = sign_in_interactive()
        self.finished.emit(status)


class WakeWordWorker(QThread):
    wake_detected = pyqtSignal()

    def __init__(self, start_paused: bool = True):
        super().__init__()
        self._listener = None
        self._start_paused = start_paused

    def run(self):
        from audio.wake_word import WakeWordListener
        self._listener = WakeWordListener(start_paused=self._start_paused)
        while not self.isInterruptionRequested():
            detected = self._listener.listen_for_wake()
            if detected and not self.isInterruptionRequested():
                self.wake_detected.emit()

    def pause(self):
        self._start_paused = True
        if self._listener is not None:
            self._listener.pause()

    def resume(self):
        self._start_paused = False
        if self._listener is not None:
            self._listener.resume()

    def stop(self):
        self.requestInterruption()
        if self._listener is not None:
            self._listener.stop()


class ProactiveReminderWorker(QThread):
    """
    Periodically checks Google Calendar (when connected) and emits
    a reminder 10 minutes before an upcoming event.
    """

    reminder_signal = pyqtSignal(str)

    def __init__(self, interval_seconds: int = 300):
        super().__init__()
        self.interval_seconds = interval_seconds
        self._notified_ids = set()

    def run(self):
        from datetime import datetime, timedelta
        import dateparser
        from services.google_auth import is_connected

        while not self.isInterruptionRequested():
            if is_connected():
                try:
                    from services.google_calendar import GoogleCalendarService
                    cal = GoogleCalendarService()
                    now = datetime.now().astimezone()
                    soon = now + timedelta(minutes=12)
                    res = cal.service.events().list(
                        calendarId="primary",
                        timeMin=now.isoformat(),
                        timeMax=soon.isoformat(),
                        maxResults=5,
                        singleEvents=True,
                        orderBy="startTime",
                    ).execute()
                    for ev in res.get("items", []):
                        ev_id = ev.get("id")
                        if ev_id in self._notified_ids:
                            continue
                        start_str = ev.get("start", {}).get("dateTime")
                        if not start_str:
                            continue
                        dt = dateparser.parse(start_str)
                        if dt and now <= dt <= now + timedelta(minutes=10):
                            self._notified_ids.add(ev_id)
                            title = ev.get("summary", "Upcoming event")
                            self.reminder_signal.emit(f"Reminder: '{title}' starts in under 10 minutes.")
                except Exception:
                    pass

            for _ in range(self.interval_seconds):
                if self.isInterruptionRequested():
                    return
                self.msleep(1000)


class MediaDownloadWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(float, str)
    finished = pyqtSignal(object)

    def __init__(self, url: str, output_dir: str, format_key: str, cookies_browser: str = "None"):
        super().__init__()
        self.url = url
        self.output_dir = output_dir
        self.format_key = format_key
        self.cookies_browser = cookies_browser
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.media_downloader import download_media

        result = download_media(
            self.url,
            output_dir=self.output_dir,
            format_key=self.format_key,
            cookies_browser=self.cookies_browser,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)


class ImageGenWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int)
    finished = pyqtSignal(object)

    def __init__(
        self,
        prompt: str,
        model_name: str,
        pipeline_type: str = "sdxl",
        negative_prompt: str = "",
        width: int = 1024,
        height: int = 1024,
        steps: int = 25,
        cfg: float = 6.5,
        seed: int = -1,
        output_dir: str = "",
    ):
        super().__init__()
        self.prompt = prompt
        self.model_name = model_name
        self.pipeline_type = pipeline_type
        self.negative_prompt = negative_prompt
        self.width = width
        self.height = height
        self.steps = steps
        self.cfg = cfg
        self.seed = seed
        self.output_dir = output_dir
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.image_generator import generate_image

        result = generate_image(
            prompt=self.prompt,
            model_name=self.model_name,
            pipeline_type=self.pipeline_type,
            negative_prompt=self.negative_prompt,
            width=self.width,
            height=self.height,
            steps=self.steps,
            cfg=self.cfg,
            seed=self.seed,
            output_dir=self.output_dir,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)


class VideoGenWorker(QThread):
    status_updated = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int)
    finished = pyqtSignal(object)

    def __init__(
        self,
        prompt: str,
        model_name: str,
        pipeline_type: str = "wan",
        negative_prompt: str = "",
        start_image_path: str = "",
        width: int = 832,
        height: int = 480,
        length: int = 49,
        fps: int = 16,
        steps: int = 20,
        cfg: float = 5.0,
        seed: int = -1,
        output_dir: str = "",
        upscale_720p: bool = False,
    ):
        super().__init__()
        self.prompt = prompt
        self.model_name = model_name
        self.pipeline_type = pipeline_type
        self.negative_prompt = negative_prompt
        self.start_image_path = start_image_path
        self.width = width
        self.height = height
        self.length = length
        self.fps = fps
        self.steps = steps
        self.cfg = cfg
        self.seed = seed
        self.output_dir = output_dir
        self.upscale_720p = upscale_720p
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        from services.video_generator import generate_video

        result = generate_video(
            prompt=self.prompt,
            model_name=self.model_name,
            pipeline_type=self.pipeline_type,
            negative_prompt=self.negative_prompt,
            start_image_path=self.start_image_path,
            width=self.width,
            height=self.height,
            length=self.length,
            fps=self.fps,
            steps=self.steps,
            cfg=self.cfg,
            seed=self.seed,
            output_dir=self.output_dir,
            upscale_720p=self.upscale_720p,
            on_status=self.status_updated.emit,
            on_progress=self.progress_updated.emit,
            cancel_check=self.is_cancelled,
        )
        self.finished.emit(result)
