# Import torch before PyQt6 on Windows to avoid c10.dll WinError 1114
try:
    import torch  # noqa: F401
except Exception:
    pass

import ctypes
from ctypes import wintypes
import sys

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication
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
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    app.setQuitOnLastWindowClosed(False)

    with open("ui/styles/themes.qss", "r", encoding="utf-8") as f:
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


if __name__ == "__main__":
    main()
