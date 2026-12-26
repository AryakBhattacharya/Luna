"""
Application lifecycle, Windows startup registration, single-instance guard,
and persistent General settings for Luna Desktop.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Callable

from PyQt6.QtCore import QObject, QSettings, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

from utils.paths import is_frozen

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_REG_NAME = "Luna"
SINGLE_INSTANCE_KEY = "LunaDesktopSingleInstance_v1"

DEFAULT_GENERAL_SETTINGS = {
    "auto_start": False,
    "start_minimized": False,
    "minimize_to_tray": True,
    "show_notifications": True,
}


def _to_bool(val, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        v = val.strip().lower()
        if v in ("1", "true", "yes", "on"):
            return True
        if v in ("0", "false", "no", "off"):
            return False
    return default


def load_general_settings(settings: QSettings | None = None) -> dict[str, bool]:
    """Load General settings safely from QSettings with defaults."""
    qs = settings or QSettings("Luna", "LunaDesktop")
    auto_start = _to_bool(
        qs.value("general/auto_start", DEFAULT_GENERAL_SETTINGS["auto_start"]),
        DEFAULT_GENERAL_SETTINGS["auto_start"],
    )
    start_minimized = _to_bool(
        qs.value("general/start_minimized", DEFAULT_GENERAL_SETTINGS["start_minimized"]),
        DEFAULT_GENERAL_SETTINGS["start_minimized"],
    )
    minimize_to_tray = _to_bool(
        qs.value("general/minimize_to_tray", DEFAULT_GENERAL_SETTINGS["minimize_to_tray"]),
        DEFAULT_GENERAL_SETTINGS["minimize_to_tray"],
    )
    show_notifications = _to_bool(
        qs.value("general/show_notifications", DEFAULT_GENERAL_SETTINGS["show_notifications"]),
        DEFAULT_GENERAL_SETTINGS["show_notifications"],
    )
    return {
        "auto_start": auto_start,
        "start_minimized": start_minimized,
        "minimize_to_tray": minimize_to_tray,
        "show_notifications": show_notifications,
    }


def save_general_settings(values: dict[str, bool], settings: QSettings | None = None) -> None:
    """Persist General settings to QSettings."""
    qs = settings or QSettings("Luna", "LunaDesktop")
    for key, default in DEFAULT_GENERAL_SETTINGS.items():
        if key in values:
            qs.setValue(f"general/{key}", bool(values[key]))
        elif qs.value(f"general/{key}") is None:
            qs.setValue(f"general/{key}", default)
    qs.sync()


def build_startup_command(minimized: bool = False) -> str:
    """Build the Windows Run command for Luna without spawning duplicate shells."""
    flag = " --minimized" if minimized else ""
    if is_frozen():
        return f'"{sys.executable}"{flag}'

    exe_path = Path(sys.executable)
    pythonw = exe_path.with_name("pythonw.exe")
    launcher = pythonw if pythonw.exists() else exe_path
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    return f'"{launcher}" "{main_py}"{flag}'


def is_windows_startup_enabled(
    reg_path: str = STARTUP_REG_PATH,
    reg_name: str = STARTUP_REG_NAME,
) -> bool:
    """Check whether Luna is currently registered in HKCU\\...\\Run."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, reg_name)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_windows_startup(
    enabled: bool,
    minimized: bool = False,
    reg_path: str = STARTUP_REG_PATH,
    reg_name: str = STARTUP_REG_NAME,
) -> tuple[bool, str]:
    """Register or unregister Luna in Windows HKCU Run startup."""
    if os.name != "nt":
        return False, "Windows startup registration is only supported on Windows."
    try:
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            reg_path,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE,
        ) as key:
            if enabled:
                cmd = build_startup_command(minimized=minimized)
                winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, reg_name)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as exc:
        return False, str(exc)


class SingleInstanceManager(QObject):
    """Prevent duplicate Luna instances and forward activation to the live window."""

    activate_requested = pyqtSignal(str)

    def __init__(self, server_name: str = SINGLE_INSTANCE_KEY, parent=None):
        super().__init__(parent)
        self.server_name = server_name
        self._server: QLocalServer | None = None

    def try_notify_existing(self, payload: str = "ACTIVATE", timeout_ms: int = 400) -> bool:
        """Return True if an existing Luna instance was reached and notified."""
        sock = QLocalSocket()
        sock.connectToServer(self.server_name)
        if not sock.waitForConnected(timeout_ms):
            return False
        try:
            sock.write(payload.encode("utf-8"))
            sock.flush()
            sock.waitForBytesWritten(timeout_ms)
            sock.waitForDisconnected(200)
        finally:
            if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                sock.disconnectFromServer()
        return True

    def start_listening(self) -> bool:
        """Start local IPC server so subsequent launches activate this instance."""
        if self._server is not None and self._server.isListening():
            return True
        QLocalServer.removeServer(self.server_name)
        server = QLocalServer(self)
        if not server.listen(self.server_name):
            return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            sock.readyRead.connect(lambda s=sock: self._read_socket(s))
            if sock.bytesAvailable() > 0:
                self._read_socket(sock)

    def _read_socket(self, sock: QLocalSocket) -> None:
        data = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip() or "ACTIVATE"
        self.activate_requested.emit(data)
        sock.close()
        sock.deleteLater()

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None
        QLocalServer.removeServer(self.server_name)
