import threading
import uuid


class TimerTool:
    """
    Manages non-blocking background timers with completion callbacks.
    """

    _active_timers = {}
    _lock = threading.Lock()
    _on_complete_callback = None

    @classmethod
    def set_completion_callback(cls, callback):
        cls._on_complete_callback = callback

    @classmethod
    def start_timer(cls, seconds: int, label: str = "Timer") -> str:
        seconds = max(1, int(seconds))
        timer_id = uuid.uuid4().hex[:6]

        def _finish():
            with cls._lock:
                cls._active_timers.pop(timer_id, None)
            msg = f"Timer finished: {label} ({seconds}s)."
            if cls._on_complete_callback:
                try:
                    cls._on_complete_callback(msg)
                except Exception:
                    pass

        timer = threading.Timer(seconds, _finish)
        timer.daemon = True
        with cls._lock:
            cls._active_timers[timer_id] = (label, timer)
        timer.start()

        return f"Started {label} for {seconds} seconds (id: {timer_id})."

    @classmethod
    def cancel_all(cls) -> str:
        with cls._lock:
            count = len(cls._active_timers)
            for _, t in cls._active_timers.values():
                t.cancel()
            cls._active_timers.clear()
        return f"Cancelled {count} active timer(s)."

    @classmethod
    def run(cls, seconds: int):
        return cls.start_timer(seconds)
