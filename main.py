import ctypes
from ctypes import wintypes
import os
import sys
import traceback

from utils.logger import get_logger, setup_logging
from utils.paths import PROJECT_ROOT, is_frozen, resource_path


if not is_frozen():
    try:
        os.chdir(PROJECT_ROOT)
    except Exception:
        pass

setup_logging(capture_stdio=is_frozen() or sys.stdout is None or sys.stderr is None)
_log = get_logger("main")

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
if is_frozen():
    # Prevent onnxruntime_pybind11_state.pyd access violation in PyInstaller on Windows.
    sys.modules.setdefault("onnxruntime", None)

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication
from services.app_lifecycle import SingleInstanceManager, load_general_settings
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
    _log.info("Creating QApplication")
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    app.setQuitOnLastWindowClosed(False)

    instance_mgr = SingleInstanceManager()
    if instance_mgr.try_notify_existing("ACTIVATE"):
        _log.info("Existing Luna instance notified; exiting.")
        sys.exit(0)

    ensure_magnitude_running()

    with open(resource_path("ui/styles/themes.qss"), "r", encoding="utf-8") as f:
        app.setStyleSheet(f.read())

    _log.info("Creating MainWindow")
    window = MainWindow()
    instance_mgr.activate_requested.connect(lambda _cmd: window.restore_from_tray())
    instance_mgr.start_listening()

    gen_cfg = load_general_settings()
    if "--minimized" in sys.argv or gen_cfg.get("start_minimized", False):
        _log.info("Starting minimized to tray")
        window.start_minimized()
    else:
        _log.info("Showing MainWindow")
        window.show()

    # Register Alt+Space global hotkey (MOD_ALT = 0x0001, VK_SPACE = 0x20)
    ctypes.windll.user32.RegisterHotKey(None, HotkeyFilter.HOTKEY_ID, 0x0001, 0x20)
    hotkey_filter = HotkeyFilter(window.toggle_visibility)
    app.installNativeEventFilter(hotkey_filter)

    try:
        sys.exit(app.exec())
    finally:
        instance_mgr.stop()
        ctypes.windll.user32.UnregisterHotKey(None, HotkeyFilter.HOTKEY_ID)
        try:
            from audio.tts_worker_client import shutdown_all_tts_workers
            shutdown_all_tts_workers()
        except Exception:
            pass
        stop_magnitude_service()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        _log.exception("Luna failed to start")
        ctypes.windll.user32.MessageBoxW(
            None,
            f"Luna failed to start:\n\n{tb[-800:]}",
            "Luna Startup Error",
            0x10,
        )
        sys.exit(1)
