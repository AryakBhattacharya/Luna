import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QEvent, QSettings
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from services.app_lifecycle import (
    SingleInstanceManager,
    build_startup_command,
    is_windows_startup_enabled,
    load_general_settings,
    save_general_settings,
    set_windows_startup,
)
from ui.components.workspaces import SettingsWorkspace


class TestGeneralSettingsAndLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_persistent_settings_and_invalid_values(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ini_path = os.path.join(tmpdir, "luna_test.ini")
            qs = QSettings(ini_path, QSettings.Format.IniFormat)

            # Missing values fall back to safe defaults
            defaults = load_general_settings(qs)
            self.assertEqual(defaults["auto_start"], False)
            self.assertEqual(defaults["start_minimized"], False)
            self.assertEqual(defaults["minimize_to_tray"], True)
            self.assertEqual(defaults["show_notifications"], True)

            # Invalid string values fall back safely
            qs.setValue("general/auto_start", "not_a_bool")
            qs.setValue("general/minimize_to_tray", "invalid")
            qs.sync()
            reloaded_bad = load_general_settings(qs)
            self.assertEqual(reloaded_bad["auto_start"], False)
            self.assertEqual(reloaded_bad["minimize_to_tray"], True)

            # Valid save + reload across instances
            save_general_settings(
                {
                    "auto_start": True,
                    "start_minimized": True,
                    "minimize_to_tray": False,
                    "show_notifications": False,
                },
                qs,
            )
            qs2 = QSettings(ini_path, QSettings.Format.IniFormat)
            loaded = load_general_settings(qs2)
            self.assertEqual(
                loaded,
                {
                    "auto_start": True,
                    "start_minimized": True,
                    "minimize_to_tray": False,
                    "show_notifications": False,
                },
            )

    def test_windows_startup_registration_real_winreg(self):
        if os.name != "nt":
            self.skipTest("Windows-only registry test")
        import winreg

        test_reg_path = r"Software\LunaTestStartup_Unit"
        test_name = "LunaUnitTest"
        try:
            ok, err = set_windows_startup(
                True, minimized=True, reg_path=test_reg_path, reg_name=test_name
            )
            self.assertTrue(ok, err)
            self.assertTrue(is_windows_startup_enabled(test_reg_path, test_name))
            cmd = build_startup_command(minimized=True)
            self.assertIn("--minimized", cmd)
            self.assertIn("main.py", cmd)

            ok_off, err_off = set_windows_startup(
                False, reg_path=test_reg_path, reg_name=test_name
            )
            self.assertTrue(ok_off, err_off)
            self.assertFalse(is_windows_startup_enabled(test_reg_path, test_name))
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_reg_path)
            except FileNotFoundError:
                pass

    def test_single_instance_ipc(self):
        import subprocess
        import sys
        import time as _t

        srv_name = f"LunaUnitTestSingleInstance_{os.getpid()}"
        mgr1 = SingleInstanceManager(server_name=srv_name)
        received = []
        mgr1.activate_requested.connect(received.append)
        self.assertTrue(mgr1.start_listening())
        try:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        "from PyQt6.QtWidgets import QApplication; "
                        "from services.app_lifecycle import SingleInstanceManager; "
                        "app = QApplication([]); "
                        f"m = SingleInstanceManager({srv_name!r}); "
                        "assert m.try_notify_existing('ACTIVATE')"
                    ),
                ],
            )
            deadline = _t.monotonic() + 8.0
            while _t.monotonic() < deadline:
                self._app.processEvents()
                if received and proc.poll() is not None:
                    break
                _t.sleep(0.02)
            self.assertEqual(proc.wait(timeout=5), 0)
            self.assertEqual(received, ["ACTIVATE"])
        finally:
            mgr1.stop()

    def test_settings_workspace_general_ui_and_dependencies(self):
        ms = SimpleNamespace(
            get_profile=lambda: {"nickname": "Zeus"},
            get_all_facts=lambda: [],
            get_facts_detailed=lambda: [],
            update_profile=lambda u: None,
        )
        ctrl = SimpleNamespace(
            manager=SimpleNamespace(memory_store=ms),
            tts=None,
            get_voice_settings=lambda: ("profile:edge_ava", None, True, ""),
        )
        with patch("services.app_lifecycle.is_windows_startup_enabled", return_value=False), \
             patch("services.app_lifecycle.load_general_settings", return_value={
                 "auto_start": False,
                 "start_minimized": False,
                 "minimize_to_tray": True,
                 "show_notifications": True,
             }), \
             patch("services.app_lifecycle.save_general_settings") as mock_save, \
             patch("services.app_lifecycle.set_windows_startup", return_value=(True, "")) as mock_reg:
            sw = SettingsWorkspace(ctrl)
            self.assertFalse(sw.auto_start_switch.isChecked())
            self.assertFalse(sw.start_minimized_switch.isEnabled())
            self.assertTrue(sw.tray_chk.isChecked())

            # Enabling auto_start enables start_minimized and registers startup
            sw.auto_start_switch.setChecked(True)
            self.assertTrue(sw.start_minimized_switch.isEnabled())
            mock_reg.assert_called_with(True, minimized=False)
            self.assertTrue(mock_save.called)

            # Toggling start_minimized updates startup command with minimized=True
            sw.start_minimized_switch.setChecked(True)
            mock_reg.assert_called_with(True, minimized=True)

            # Graceful failure handling when startup registration fails
            with patch("services.app_lifecycle.set_windows_startup", return_value=(False, "Access denied")):
                sw.auto_start_switch.setChecked(False)
                self.assertTrue(sw.auto_start_switch.isChecked())
                self.assertFalse(sw.general_status_lbl.isHidden())
                self.assertIn("Access denied", sw.general_status_lbl.text())

    def test_main_window_tray_menu_and_lifecycle(self):
        from ui.main_window import MainWindow

        with patch("ui.main_window.WakeWordWorker") as mock_ww_cls, \
             patch("ui.main_window.ProactiveReminderWorker") as mock_rw_cls:
            ww_inst = MagicMock()
            ww_inst._paused = False
            mock_ww_cls.return_value = ww_inst
            rw_inst = MagicMock()
            mock_rw_cls.return_value = rw_inst

            win = MainWindow()
            try:
                # Single tray icon guard
                first_tray = win.tray
                win._init_tray()
                self.assertIs(win.tray, first_tray)

                # Verify all 6 required tray menu actions exist
                labels = [a.text() for a in win.tray.contextMenu().actions() if not a.isSeparator()]
                self.assertEqual(
                    labels,
                    [
                        "Open Luna",
                        "Start New Chat",
                        "Start Voice Chat",
                        "Disable Wake Word Detection",
                        "Settings",
                        "Exit Luna",
                    ],
                )

                # Start minimized keeps window hidden and wake word active
                win.start_minimized()
                self.assertFalse(win.isVisible())

                # Tray click restores window
                win._on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
                self.assertTrue(win.isVisible())

                # Close with minimize_to_tray=True hides instead of exiting
                win.settings_ws.tray_chk.setChecked(True)
                ev = QCloseEvent()
                win.closeEvent(ev)
                self.assertFalse(ev.isAccepted())
                self.assertFalse(win.isVisible())
                self.assertFalse(win._exiting)

                # Tray double-click restores window
                win._on_tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
                self.assertTrue(win.isVisible())

                # Tray wake word toggle pauses and updates menu label
                win._tray_toggle_wake_word()
                ww_inst.pause.assert_called()
                ww_inst._paused = True
                win._update_tray_state()
                self.assertEqual(win.tray_wake_action.text(), "Enable Wake Word Detection")

                # Tray menu actions invoke real MainWindow handlers
                with patch.object(win, "_start_new_chat_from_home") as mock_new, \
                     patch.object(win, "on_speak_from_home") as mock_voice, \
                     patch.object(win, "open_settings") as mock_settings:
                    win._tray_start_new_chat()
                    mock_new.assert_called_once()
                    win._tray_start_voice_chat()
                    mock_voice.assert_called_once()
                    win._tray_open_settings()
                    mock_settings.assert_called_once()

                # Close with minimize_to_tray=False triggers full exit
                win.settings_ws.tray_chk.setChecked(False)
                with patch.object(self._app, "quit") as mock_quit:
                    ev2 = QCloseEvent()
                    win.closeEvent(ev2)
                    self.assertTrue(ev2.isAccepted())
                    self.assertTrue(win._exiting)
                    ww_inst.stop.assert_called()
                    rw_inst.stop.assert_called()
                    mock_quit.assert_called_once()
            finally:
                win._exiting = True
                if getattr(win, "tray", None) is not None:
                    win.tray.hide()
                win.close()

    def test_error_handling_unavailable_tray_and_stale_ipc(self):
        from ui.main_window import MainWindow

        # Failed IPC communication when no server is listening returns False gracefully
        dead_mgr = SingleInstanceManager(server_name=f"LunaNonExistent_{os.getpid()}")
        self.assertFalse(dead_mgr.try_notify_existing("ACTIVATE", timeout_ms=100))

        # Stale server cleanup: start_listening recovers even after a stale socket exists
        stale_name = f"LunaStale_{os.getpid()}"
        mgr1 = SingleInstanceManager(server_name=stale_name)
        self.assertTrue(mgr1.start_listening())
        mgr1._server.close()  # simulate abrupt drop without removeServer
        mgr1._server = None
        mgr2 = SingleInstanceManager(server_name=stale_name)
        self.assertTrue(mgr2.start_listening())
        mgr2.stop()

        # Unavailable system tray: start_minimized uses showMinimized() and closeEvent exits
        with patch("ui.main_window.WakeWordWorker") as mock_ww_cls, \
             patch("ui.main_window.ProactiveReminderWorker") as mock_rw_cls, \
             patch("ui.main_window.QSystemTrayIcon.isSystemTrayAvailable", return_value=False):
            mock_ww_cls.return_value = MagicMock()
            mock_rw_cls.return_value = MagicMock()
            win = MainWindow()
            try:
                self.assertIsNone(win.tray)
                with patch.object(win, "showMinimized") as mock_min:
                    win.start_minimized()
                    mock_min.assert_called_once()
                win.settings_ws.tray_chk.setChecked(True)
                with patch.object(self._app, "quit") as mock_quit:
                    ev = QCloseEvent()
                    win.closeEvent(ev)
                    self.assertTrue(ev.isAccepted())
                    self.assertTrue(win._exiting)
                    mock_quit.assert_called_once()
            finally:
                win._exiting = True
                win.close()


if __name__ == "__main__":
    unittest.main()
