import os
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QLineEdit, QPushButton,
    QLabel, QHBoxLayout, QScrollArea, QSystemTrayIcon, QMenu, QStyle,
    QFileDialog, QListWidget, QListWidgetItem, QFrame
)
from PyQt6.QtCore import QTimer, pyqtSignal, Qt
from PyQt6.QtGui import QAction, QKeySequence, QShortcut

from engine.tools.timer_tool import TimerTool
from ui.controller import UIController
from ui.components.chat_bubble import ChatBubble
from ui.components.floating_pill import FloatingPill
from ui.components.mic_button import MicButton
from ui.components.settings_dialog import SettingsDialog
from ui.worker import Worker, VoiceWorker, WakeWordWorker, ProactiveReminderWorker


class MainWindow(QWidget):
    timer_finished_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()

        self.controller = UIController()
        self._active_voice_conversation = False
        self._silence_streak = 0
        self._attached_file = None
        self._stream_bubble = None
        self._is_processing = False
        self._cancelled = False
        self.pill = FloatingPill()
        self.pill.clicked.connect(self.toggle_visibility)

        self.wake_worker = WakeWordWorker(start_paused=True)
        self.wake_worker.wake_detected.connect(self.on_wake_detected)
        self.wake_worker.start()

        self.setWindowTitle("Luna")
        self.resize(780, 720)

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(10)

        # Left sidebar: New Chat + Saved Chat History
        self.sidebar = QFrame()
        self.sidebar.setFixedWidth(220)
        sb_layout = QVBoxLayout(self.sidebar)
        sb_layout.setContentsMargins(0, 0, 0, 0)
        sb_layout.setSpacing(8)

        self.new_chat_btn = QPushButton("+ New Chat")
        self.new_chat_btn.clicked.connect(self.start_new_chat)
        sb_layout.addWidget(self.new_chat_btn)

        self.history_list = QListWidget()
        self.history_list.itemClicked.connect(self.on_session_selected)
        sb_layout.addWidget(self.history_list)

        self.delete_chat_btn = QPushButton("Delete Selected Chat")
        self.delete_chat_btn.setStyleSheet("background-color: #1F2937; color: #F87171;")
        self.delete_chat_btn.clicked.connect(self.delete_selected_chat)
        sb_layout.addWidget(self.delete_chat_btn)

        root_layout.addWidget(self.sidebar)

        # Right main chat pane
        chat_pane = QWidget()
        layout = QVBoxLayout(chat_pane)
        layout.setContentsMargins(0, 0, 0, 0)

        # Header bar: Sidebar toggle + Status + Settings
        header = QHBoxLayout()
        self.sidebar_btn = QPushButton("☰")
        self.sidebar_btn.setToolTip("Toggle Chat History")
        self.sidebar_btn.setFixedWidth(36)
        self.sidebar_btn.clicked.connect(lambda: self.sidebar.setVisible(not self.sidebar.isVisible()))
        header.addWidget(self.sidebar_btn)

        self.status = QLabel("Idle")
        header.addWidget(self.status)
        header.addStretch()

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.clicked.connect(self.open_settings)
        header.addWidget(self.settings_btn)
        layout.addLayout(header)

        # Scroll area
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)

        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout()
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch()

        self.chat_container.setLayout(self.chat_layout)
        self.scroll.setWidget(self.chat_container)
        layout.addWidget(self.scroll)

        # Bottom bar: unified chat box (+ inside field) + Send/Stop + Mic
        bottom = QHBoxLayout()

        input_box = QFrame()
        input_box.setObjectName("inputBox")
        input_box_layout = QHBoxLayout(input_box)
        input_box_layout.setContentsMargins(6, 2, 8, 2)
        input_box_layout.setSpacing(4)

        self.upload_btn = QPushButton("+")
        self.upload_btn.setObjectName("attachPlusBtn")
        self.upload_btn.setFixedSize(30, 30)
        self.upload_btn.setToolTip("Attach file, document, or image")
        input_box_layout.addWidget(self.upload_btn)

        self.input = QLineEdit()
        self.input.setObjectName("chatInput")
        self.input.setPlaceholderText("Ask Luna anything or issue a command... (Alt+Space to toggle)")
        input_box_layout.addWidget(self.input)

        bottom.addWidget(input_box, 1)

        self.send_btn = QPushButton("Send")
        bottom.addWidget(self.send_btn)

        self.mic_btn = MicButton()
        bottom.addWidget(self.mic_btn)

        layout.addLayout(bottom)
        root_layout.addWidget(chat_pane, 1)

        # Events
        self.upload_btn.clicked.connect(self.attach_file)
        self.send_btn.clicked.connect(self.on_send_or_stop)
        self.input.returnPressed.connect(self.handle_text)
        self.mic_btn.clicked.connect(self.on_mic_clicked)
        QShortcut(QKeySequence("Escape"), self).activated.connect(self.controller.stop_speaking)

        # Timer & proactive calendar notifications
        self.timer_finished_signal.connect(self._on_timer_finished)
        TimerTool.set_completion_callback(lambda msg: self.timer_finished_signal.emit(msg))

        self.reminder_worker = ProactiveReminderWorker(interval_seconds=300)
        self.reminder_worker.reminder_signal.connect(self._on_proactive_reminder)
        self.reminder_worker.start()

        # System tray
        self._init_tray()

        # Populate saved chat history sidebar (startup always begins on a New Chat)
        self.refresh_history_sidebar()

    def _init_tray(self):
        self.tray = QSystemTrayIcon(self)
        icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.tray.setIcon(icon)
        self.tray.setToolTip("Luna Assistant (Alt+Space)")

        menu = QMenu(self)
        toggle_action = QAction("Show / Hide Luna", self)
        toggle_action.triggered.connect(self.toggle_visibility)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(QApplication.instance().quit)

        menu.addAction(toggle_action)
        menu.addSeparator()
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self.toggle_visibility()
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        self.tray.show()

    def _in_tray_mode(self) -> bool:
        return not self.isVisible() or self.isMinimized()

    def toggle_visibility(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
            if not self._active_voice_conversation:
                self.wake_worker.resume()
        else:
            self._active_voice_conversation = False
            self.pill.hide()
            self.wake_worker.pause()
            self.showNormal()
            self.activateWindow()
            self.raise_()
            self.input.setFocus()
            self.status.setText("Idle")

    def closeEvent(self, event):
        event.ignore()
        self.hide()
        if not self._active_voice_conversation:
            self.wake_worker.resume()
        self.tray.showMessage("Luna", "Running in tray. Say 'Luna' to talk or press Alt+Space.", QSystemTrayIcon.MessageIcon.Information, 2500)

    def _clear_chat_bubbles(self):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def refresh_history_sidebar(self):
        self.history_list.clear()
        for sess in self.controller.list_sessions():
            item = QListWidgetItem(sess["title"])
            item.setData(Qt.ItemDataRole.UserRole, sess["id"])
            self.history_list.addItem(item)
            if sess["id"] == self.controller.manager.current_session_id:
                self.history_list.setCurrentItem(item)

    def start_new_chat(self):
        self.controller.new_chat()
        self._clear_chat_bubbles()
        self.refresh_history_sidebar()
        self.status.setText("New Chat")

    def on_session_selected(self, item: QListWidgetItem):
        sid = item.data(Qt.ItemDataRole.UserRole)
        if not sid:
            return
        msgs = self.controller.load_session(sid)
        self._clear_chat_bubbles()
        for msg in msgs:
            self.add_message(msg["content"], msg["role"] == "user")
        self.status.setText("Idle")

    def delete_selected_chat(self):
        item = self.history_list.currentItem()
        if item is None:
            return
        sid = item.data(Qt.ItemDataRole.UserRole)
        if sid:
            was_current = (sid == self.controller.manager.current_session_id)
            self.controller.delete_session(sid)
            if was_current:
                self._clear_chat_bubbles()
            self.refresh_history_sidebar()

    def open_settings(self):
        voice, device, use_cloning, voice_sample = self.controller.get_voice_settings()
        dlg = SettingsDialog(voice, device, use_cloning=use_cloning, voice_sample=voice_sample, parent=self)
        if dlg.exec():
            vals = dlg.get_values()
            self.controller.apply_settings(
                vals["voice_choice"],
                vals["device"],
                vals["conversation_model"],
            )
            self.status.setText("Settings saved")

    def _on_timer_finished(self, msg: str):
        self.add_message(msg, False)
        self.tray.showMessage("Luna Timer", msg, QSystemTrayIcon.MessageIcon.Information, 4000)

    def _on_proactive_reminder(self, msg: str):
        self.add_message(msg, False)
        self.tray.showMessage("Luna Reminder", msg, QSystemTrayIcon.MessageIcon.Information, 5000)
        if self._in_tray_mode():
            self.pill.show_pill(msg, "#10B981")

    # ------------------------
    # Wake Word & Mic Triggers
    # ------------------------
    def _play_wake_chime(self):
        try:
            import numpy as np
            import sounddevice as sd

            sr = 24000
            t1 = np.linspace(0, 0.08, int(sr * 0.08), False)
            t2 = np.linspace(0, 0.11, int(sr * 0.11), False)
            n1 = np.sin(2 * np.pi * 587.33 * t1) * np.hanning(len(t1)) * 0.25
            n2 = np.sin(2 * np.pi * 880.00 * t2) * np.hanning(len(t2)) * 0.25
            chime = np.concatenate([n1, n2]).astype(np.float32)
            sd.play(chime, samplerate=sr)
            sd.wait()
        except Exception:
            pass

    def on_wake_detected(self):
        if not self._in_tray_mode() or self._active_voice_conversation:
            return
        self._active_voice_conversation = True
        self._silence_streak = 0
        self.pill.show_pill("Awake — Listening...", "#3B82F6")
        self._play_wake_chime()
        self.handle_voice()

    def on_mic_clicked(self):
        if self._active_voice_conversation:
            return
        self._active_voice_conversation = True
        self._silence_streak = 0
        self.handle_voice()

    # ------------------------
    # Typing Bubble
    # ------------------------
    def show_typing(self):
        self.typing_bubble = ChatBubble("__typing__", False)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self.typing_bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def remove_typing(self):
        if hasattr(self, "typing_bubble") and self.typing_bubble is not None:
            self.typing_bubble.setParent(None)
            self.typing_bubble.deleteLater()
            self.typing_bubble = None

    # ------------------------
    # FILE UPLOAD
    # ------------------------
    def attach_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Attach File for Luna",
            "",
            "All Supported (*.*);;Documents (*.txt *.md *.pdf *.csv *.json);;Images (*.png *.jpg *.jpeg *.webp);;Code (*.py *.js *.ts *.html)",
        )
        if path:
            self._attached_file = path
            self.status.setText(f"Attached: {os.path.basename(path)}")

    # ------------------------
    # TEXT INPUT & STOP (THREADING)
    # ------------------------
    def _set_processing(self, active: bool):
        self._is_processing = active
        if active:
            self.send_btn.setText("■ Stop")
            self.send_btn.setStyleSheet("background-color: #DC2626; color: #FFFFFF;")
        else:
            self.send_btn.setText("Send")
            self.send_btn.setStyleSheet("")

    def on_send_or_stop(self):
        if self._is_processing:
            self.cancel_processing()
        else:
            self.handle_text()

    def cancel_processing(self):
        self._cancelled = True
        self._active_voice_conversation = False
        self.controller.stop_speaking()
        self.remove_typing()
        self._stream_bubble = None
        self.mic_btn.setEnabled(True)
        self._set_processing(False)
        self.pill.hide()
        self.status.setText("Stopped")

    def handle_text(self):
        if self._is_processing:
            return
        text = self.input.text().strip()
        attachment = self._attached_file
        if not text and not attachment:
            return

        display_text = text if text else f"[Attached: {os.path.basename(attachment)}]"
        if text and attachment:
            display_text = f"{text}\n[Attached: {os.path.basename(attachment)}]"

        self.add_message(display_text, True)
        self.input.clear()
        self._attached_file = None

        self._cancelled = False
        self._set_processing(True)
        self.status.setText("Thinking...")
        self.show_typing()

        self.worker = Worker(self.controller, text or "Analyze this file.", attachment_path=attachment)
        self.worker.finished.connect(self.on_response)
        self.worker.start()

    # ------------------------
    # VOICE INPUT (THREADING)
    # ------------------------
    def handle_voice(self):
        self.wake_worker.pause()
        self._cancelled = False
        self._set_processing(True)
        self.mic_btn.setEnabled(False)
        self.status.setText("Listening...")
        self._stream_bubble = None
        if self._active_voice_conversation and self._in_tray_mode():
            self.pill.show_pill("Listening...", "#3B82F6")

        attachment = self._attached_file
        self._attached_file = None

        self.voice_worker = VoiceWorker(self.controller, attachment_path=attachment)
        self.voice_worker.user_text_ready.connect(self._on_voice_user_text)
        self.voice_worker.chunk_received.connect(self._on_voice_chunk)
        self.voice_worker.speaking_started.connect(
            lambda: self.pill.show_pill("Speaking...", "#10B981")
            if self._active_voice_conversation and self._in_tray_mode()
            else None
        )
        self.voice_worker.finished.connect(self.on_voice_response)
        self.voice_worker.start()

    def _on_voice_user_text(self, text: str):
        if self._cancelled:
            return
        self.add_message(text, True)
        self.status.setText("Thinking & Speaking...")
        self._stream_bubble = ChatBubble("", False)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self._stream_bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def _on_voice_chunk(self, delta: str):
        if self._cancelled or self._stream_bubble is None:
            return
        self._stream_bubble.label.setText(self._stream_bubble.label.text() + delta)
        self.chat_container.adjustSize()
        self.scroll_to_bottom()

    def on_voice_response(self, text, response):
        self.mic_btn.setEnabled(True)
        if self._cancelled:
            self._set_processing(False)
            return

        if not text:
            if self._active_voice_conversation:
                self._silence_streak += 1
                if self._silence_streak < 2:
                    if self._in_tray_mode():
                        self.pill.show_pill("Listening...", "#3B82F6")
                    self.handle_voice()
                    return
                self._end_voice_conversation()
            else:
                self._set_processing(False)
                self.status.setText("Idle")
            return

        self._silence_streak = 0
        if self._stream_bubble is not None:
            if not self._stream_bubble.label.text().strip() and response:
                self._stream_bubble.label.setText(str(response))
            self._stream_bubble = None
            self._set_processing(False)
            self.status.setText("Idle")
            self.refresh_history_sidebar()
        else:
            self.add_message(text, True)
            self.on_response(response)

        lower_text = text.lower()
        if any(phrase in lower_text for phrase in ("goodbye", "go to sleep", "stop listening", "that's all")):
            self._end_voice_conversation()
            return

        if self._active_voice_conversation:
            if self._in_tray_mode():
                self.pill.show_pill("Listening...", "#3B82F6")
            self.handle_voice()

    def _end_voice_conversation(self):
        self._active_voice_conversation = False
        self._silence_streak = 0
        self._set_processing(False)
        self.pill.hide()
        if self._in_tray_mode():
            self.wake_worker.resume()
        self.status.setText("Idle")

    # ------------------------
    # RESPONSE HANDLER
    # ------------------------
    def on_response(self, response):
        self.remove_typing()
        self._set_processing(False)
        if self._cancelled:
            return

        if isinstance(response, list):
            for r in response:
                self.typewriter_effect(r)
        else:
            self.typewriter_effect(response)

        self.refresh_history_sidebar()
        self.status.setText("Idle")

    # ------------------------
    # TYPEWRITER EFFECT
    # ------------------------
    def typewriter_effect(self, text):
        bubble = ChatBubble("", False)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)

        self.current_text = ""
        self.full_text = text
        self.current_index = 0

        self.timer = QTimer()
        self.timer.timeout.connect(lambda: self._update_typing(bubble))
        self.timer.start(15)

    def _update_typing(self, bubble):
        if self.current_index < len(self.full_text):
            self.current_text += self.full_text[self.current_index]
            bubble.label.setText(self.current_text)
            self.current_index += 1
            self.scroll_to_bottom()
        else:
            self.timer.stop()

    # ------------------------
    # ADD MESSAGE
    # ------------------------
    def add_message(self, text, is_user):
        bubble = ChatBubble(text, is_user)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def scroll_to_bottom(self):
        QTimer.singleShot(0, self._do_scroll)

    def _do_scroll(self):
        scrollbar = self.scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
