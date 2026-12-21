import ctypes
from ctypes import wintypes
import faulthandler
import os
import sys
import traceback

from utils.paths import app_data_path, is_frozen, resource_path


def _setup_frozen_logging():
    """Ensure stdout/stderr and native faulthandler write to a log file when windowed."""
    if not is_frozen():
        return None
    log_path = app_data_path("luna.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "w", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file
    faulthandler.enable(file=log_file)
    return log_file


_LOG_FILE = _setup_frozen_logging()

# Load torch before PyQt6 on Windows to prevent c10.dll WinError 1114
# when voice/STT (ctranslate2/faster_whisper) initializes later.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
# Use Qt software rendering on Windows to prevent DWM/GPU black-region artifacts on resize.
os.environ.setdefault("QT_OPENGL", "software")
os.environ.setdefault("QSG_RHI_BACKEND", "software")
try:
    import torch  # noqa: F401
except Exception:
    pass

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication
from services.magnitude_lifecycle import ensure_magnitude_running, stop_magnitude_service
from ui.main_window import MainWindow


class HotkeyFilter(QAbstractNativeEventFilter):
    """
    Listens for Windows WM_HOTKEY (Alt+Space) to toggle Luna's overlay window.
    """

    WM_HOTKEY = 0x0312
    HOTKEY_ID = 1

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                self.callback()
                return True, 0
        return False, 0


def main():
    ensure_magnitude_running()
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    app.setQuitOnLastWindowClosed(False)

    with open(resource_path("ui/styles/themes.qss"), "r", encoding="utf-8") as f:
        app.setStyleSheet(f.read())

    window = MainWindow()
    window.show()

    # Register Alt+Space global hotkey (MOD_ALT = 0x0001, VK_SPACE = 0x20)
    ctypes.windll.user32.RegisterHotKey(None, HotkeyFilter.HOTKEY_ID, 0x0001, 0x20)
    hotkey_filter = HotkeyFilter(window.toggle_visibility)
    app.installNativeEventFilter(hotkey_filter)

    try:
        sys.exit(app.exec())
    finally:
        ctypes.windll.user32.UnregisterHotKey(None, HotkeyFilter.HOTKEY_ID)
        stop_magnitude_service()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        if _LOG_FILE is not None:
            _LOG_FILE.write(tb)
            _LOG_FILE.flush()
        else:
            print(tb, file=sys.stderr)
        ctypes.windll.user32.MessageBoxW(
            None,
            f"Luna failed to start:\n\n{tb[-800:]}",
            "Luna Startup Error",
            0x10,
        )
        sys.exit(1)
