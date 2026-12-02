from PyQt6.QtCore import QThread, pyqtSignal


class Worker(QThread):
    finished = pyqtSignal(object)

    def __init__(self, controller, text, attachment_path=None):
        super().__init__()
        self.controller = controller
        self.text = text
        self.attachment_path = attachment_path

    def run(self):
        response = self.controller.process_text(self.text, attachment_path=self.attachment_path)
        self.finished.emit(response)


class VoiceWorker(QThread):
    user_text_ready = pyqtSignal(str)
    chunk_received = pyqtSignal(str)
    speaking_started = pyqtSignal()
    finished = pyqtSignal(object, object)

    def __init__(self, controller, attachment_path=None):
        super().__init__()
        self.controller = controller
        self.attachment_path = attachment_path

    def run(self):
        text, response = self.controller.process_voice(
            on_user_text=self.user_text_ready.emit,
            on_chunk=self.chunk_received.emit,
            on_speaking=self.speaking_started.emit,
            attachment_path=self.attachment_path,
        )
        self.finished.emit(text, response)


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
    Periodically checks Google Calendar (when token.pickle exists) and emits
    a reminder 10 minutes before an upcoming event.
    """

    reminder_signal = pyqtSignal(str)

    def __init__(self, interval_seconds: int = 300):
        super().__init__()
        self.interval_seconds = interval_seconds
        self._notified_ids = set()

    def run(self):
        import os
        from datetime import datetime, timedelta
        import dateparser

        while not self.isInterruptionRequested():
            if os.path.exists("services/token.pickle"):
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
