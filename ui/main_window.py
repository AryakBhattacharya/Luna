import os
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QLineEdit, QPlainTextEdit, QPushButton,
    QLabel, QHBoxLayout, QScrollArea, QSystemTrayIcon, QMenu, QStyle,
    QFileDialog, QFrame, QMessageBox, QTreeWidget, QTreeWidgetItem,
    QStackedWidget, QInputDialog, QSizePolicy
)
from PyQt6.QtCore import QTimer, pyqtSignal, Qt
from PyQt6.QtGui import QAction, QKeySequence, QShortcut

from engine.tools.timer_tool import TimerTool
from ui.controller import UIController
from ui.components.chat_bubble import ChatBubble
from ui.components.download_tab import MediaDownloaderTab
from ui.components.floating_pill import FloatingPill
from ui.components.image_gen_tab import ImageGenTab
from ui.components.mic_button import MicButton
from ui.components.settings_dialog import SettingsDialog
from ui.components.video_gen_tab import VideoGenTab
from ui.worker import Worker, VoiceWorker, WakeWordWorker, ProactiveReminderWorker


class ChatInputEdit(QPlainTextEdit):
    """Multi-line chat composer input: Enter sends, Shift+Enter inserts a newline."""

    returnPressed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chatInput")
        self.setPlaceholderText("Ask anything, or issue a command... (Shift+Enter for new line, Alt+Space to toggle)")
        self.setMinimumHeight(34)
        self.setMaximumHeight(120)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.textChanged.connect(self._adjust_height)
        self._adjust_height()

    def _adjust_height(self):
        doc_height = self.document().size().height()
        line_h = self.fontMetrics().lineSpacing()
        target = int(max(34, min(120, doc_height * line_h + 12 if doc_height < 10 else doc_height + 12)))
        self.setFixedHeight(target)

    def text(self) -> str:
        return self.toPlainText()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
            else:
                self.returnPressed.emit()
            return
        super().keyPressEvent(event)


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
        self.resize(920, 740)

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # =========================================================
        # LEFT SIDEBAR: + New Conversation | Projects Tree | Settings
        # =========================================================
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(250)
        sb_layout = QVBoxLayout(self.sidebar)
        sb_layout.setContentsMargins(12, 12, 12, 12)
        sb_layout.setSpacing(10)

        self.new_chat_btn = QPushButton("+  New Conversation")
        self.new_chat_btn.setObjectName("newChatBtn")
        self.new_chat_btn.clicked.connect(self.start_new_chat)
        sb_layout.addWidget(self.new_chat_btn)

        self.downloads_btn = QPushButton("⬇  Downloads")
        self.downloads_btn.setObjectName("sidebarNavBtn")
        self.downloads_btn.setCheckable(True)
        self.downloads_btn.setToolTip("Download media from YouTube, Facebook, Instagram, Threads, X, Reddit & /share/ links")
        self.downloads_btn.clicked.connect(self.open_downloads_tab)
        sb_layout.addWidget(self.downloads_btn)

        self.image_gen_btn = QPushButton("🖼  Image Gen")
        self.image_gen_btn.setObjectName("sidebarNavBtn")
        self.image_gen_btn.setCheckable(True)
        self.image_gen_btn.setToolTip("Generate images locally via ComfyUI (SDXL / FLUX)")
        self.image_gen_btn.clicked.connect(self.open_image_gen_tab)
        sb_layout.addWidget(self.image_gen_btn)

        self.video_gen_btn = QPushButton("🎬  Video Gen")
        self.video_gen_btn.setObjectName("sidebarNavBtn")
        self.video_gen_btn.setCheckable(True)
        self.video_gen_btn.setToolTip("Generate videos locally via ComfyUI (Wan 2.1/2.2 / LTX-Video)")
        self.video_gen_btn.clicked.connect(self.open_video_gen_tab)
        sb_layout.addWidget(self.video_gen_btn)

        proj_hdr = QHBoxLayout()
        proj_hdr.setContentsMargins(4, 4, 2, 0)
        proj_lbl = QLabel("Projects")
        proj_lbl.setStyleSheet("color: #6B7280; font-weight: 600; font-size: 9pt;")
        proj_hdr.addWidget(proj_lbl)
        proj_hdr.addStretch()

        self.add_project_btn = QPushButton("+")
        self.add_project_btn.setObjectName("iconBtn")
        self.add_project_btn.setFixedSize(24, 24)
        self.add_project_btn.setToolTip("Link Project Folder")
        self.add_project_btn.clicked.connect(self.link_project_folder)
        proj_hdr.addWidget(self.add_project_btn)

        self.remove_project_btn = QPushButton("−")
        self.remove_project_btn.setObjectName("iconBtn")
        self.remove_project_btn.setFixedSize(24, 24)
        self.remove_project_btn.setToolTip("Unlink Selected Project")
        self.remove_project_btn.clicked.connect(self.unlink_selected_project)
        proj_hdr.addWidget(self.remove_project_btn)
        sb_layout.addLayout(proj_hdr)

        self.project_tree = QTreeWidget()
        self.project_tree.setObjectName("projectTree")
        self.project_tree.setHeaderHidden(True)
        self.project_tree.setIndentation(14)
        self.project_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.project_tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        self.project_tree.itemClicked.connect(self._on_tree_item_clicked)
        sb_layout.addWidget(self.project_tree, 1)

        self.settings_btn = QPushButton("⚙  Settings")
        self.settings_btn.setObjectName("sidebarFooterBtn")
        self.settings_btn.setToolTip("Settings, Google Account & User Profile")
        self.settings_btn.clicked.connect(self.open_settings)
        sb_layout.addWidget(self.settings_btn)

        root_layout.addWidget(self.sidebar)

        # =========================================================
        # RIGHT MAIN PANE: Minimal Header | Welcome/Chat | Composer
        # =========================================================
        main_pane = QWidget()
        layout = QVBoxLayout(main_pane)
        layout.setContentsMargins(18, 12, 18, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self.sidebar_btn = QPushButton("☰")
        self.sidebar_btn.setObjectName("iconBtn")
        self.sidebar_btn.setToolTip("Toggle Sidebar")
        self.sidebar_btn.setFixedSize(28, 28)
        self.sidebar_btn.clicked.connect(lambda: self.sidebar.setVisible(not self.sidebar.isVisible()))
        header.addWidget(self.sidebar_btn)

        self.status = QLabel("Idle")
        self.status.setStyleSheet("color: #9CA3AF; font-size: 9.5pt; padding-left: 6px;")
        header.addWidget(self.status)
        header.addStretch()
        layout.addLayout(header)

        # Center stack: Welcome view (empty chat) vs Scrollable chat messages
        self.main_stack = QStackedWidget()
        chat_pane = QWidget()
        chat_pane_layout = QVBoxLayout(chat_pane)
        chat_pane_layout.setContentsMargins(0, 0, 0, 0)
        chat_pane_layout.setSpacing(10)

        self.center_stack = QStackedWidget()

        welcome_widget = QWidget()
        w_layout = QVBoxLayout(welcome_widget)
        w_layout.addStretch()
        self.welcome_label = QLabel(self._welcome_text())
        self.welcome_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_label.setStyleSheet("font-size: 16pt; font-weight: 600; color: #E5E7EB;")
        w_layout.addWidget(self.welcome_label)
        self.welcome_sub = QLabel("Link a project folder below or ask Luna to run a task.")
        self.welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_sub.setStyleSheet("font-size: 9.5pt; color: #6B7280; margin-top: 4px;")
        w_layout.addWidget(self.welcome_sub)
        w_layout.addStretch()
        self.center_stack.addWidget(welcome_widget)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout()
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch()
        self.chat_container.setLayout(self.chat_layout)
        self.scroll.setWidget(self.chat_container)
        self.center_stack.addWidget(self.scroll)

        self.center_stack.setCurrentIndex(0)
        chat_pane_layout.addWidget(self.center_stack, 1)

        # Unified Bottom Composer Box (Project Pill + Input + Tools/Mic/Send)
        composer = QFrame()
        composer.setObjectName("composerBox")
        comp_layout = QVBoxLayout(composer)
        comp_layout.setContentsMargins(12, 8, 12, 8)
        comp_layout.setSpacing(6)

        pill_row = QHBoxLayout()
        pill_row.setContentsMargins(0, 0, 0, 0)
        self.project_pill_btn = QPushButton("📁 No Project ▾")
        self.project_pill_btn.setObjectName("projectPillBtn")
        self.project_pill_btn.setToolTip("Select or link a project directory")
        self.project_pill_btn.clicked.connect(self._show_project_menu)
        pill_row.addWidget(self.project_pill_btn)

        self.attach_label = QLabel("")
        self.attach_label.setStyleSheet("color: #60A5FA; font-size: 8.5pt; padding-left: 6px;")
        pill_row.addWidget(self.attach_label)
        pill_row.addStretch()
        comp_layout.addLayout(pill_row)

        self.input = ChatInputEdit()
        comp_layout.addWidget(self.input)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)

        self.upload_btn = QPushButton("+")
        self.upload_btn.setObjectName("iconBtn")
        self.upload_btn.setFixedSize(28, 28)
        self.upload_btn.setToolTip("Attach file, document, or image")
        toolbar.addWidget(self.upload_btn)

        self.model_selector_btn = QPushButton(self._active_model_label())
        self.model_selector_btn.setObjectName("modelSelectorBtn")
        self.model_selector_btn.setToolTip("Select a unified model (no model switching delay) or Auto split-brain routing")
        self.model_selector_btn.clicked.connect(self._show_model_menu)
        toolbar.addWidget(self.model_selector_btn)

        toolbar.addStretch()

        self.mic_btn = MicButton()
        toolbar.addWidget(self.mic_btn)

        self.send_btn = QPushButton("→")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedHeight(28)
        toolbar.addWidget(self.send_btn)

        comp_layout.addLayout(toolbar)
        chat_pane_layout.addWidget(composer)

        self.main_stack.addWidget(chat_pane)

        self.download_tab = MediaDownloaderTab(self)
        self.download_tab.status_changed.connect(self.status.setText)
        self.download_tab.open_accounts_requested.connect(lambda: self.open_settings(initial_tab=3))
        self.main_stack.addWidget(self.download_tab)

        self.image_gen_tab = ImageGenTab(self)
        self.image_gen_tab.status_changed.connect(self.status.setText)
        self.image_gen_tab.send_to_video_requested.connect(self._send_image_to_video)
        self.main_stack.addWidget(self.image_gen_tab)

        self.video_gen_tab = VideoGenTab(self)
        self.video_gen_tab.status_changed.connect(self.status.setText)
        self.main_stack.addWidget(self.video_gen_tab)

        self.main_stack.setCurrentIndex(0)
        layout.addWidget(self.main_stack, 1)

        root_layout.addWidget(main_pane, 1)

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

        self._init_tray()
        self._update_project_pill()
        self.refresh_history_sidebar()

    # ------------------------
    # Helpers: Welcome, Model & Tray
    # ------------------------
    def _welcome_text(self) -> str:
        profile = self.controller.manager.memory_store.get_profile()
        who = (profile.get("nickname") or profile.get("name") or "").strip()
        if who:
            return f"Welcome back, {who.split()[0]}. Where should we pick up?"
        return "Welcome back. Where should we pick up?"

    def _active_model_label(self) -> str:
        override = self.controller.manager.llm.get_active_model()
        if override:
            _, mod = override
            for opt in self.controller.manager.llm.get_available_models():
                if opt["provider"] == override[0] and opt["model"] == mod:
                    return f"✦ {opt['label']} ▾"
            return f"✦ {mod} ▾"
        return "✦ Auto (Split-Brain) ▾"

    def _show_model_menu(self):
        menu = QMenu(self)
        current = self.controller.manager.llm.get_active_model()
        for opt in self.controller.manager.llm.get_available_models():
            prov = opt["provider"]
            mod = opt["model"]
            is_selected = (current is None and prov is None) or (current == (prov, mod))
            prefix = "✓ " if is_selected else "   "
            act = menu.addAction(f"{prefix}{opt['label']}")
            act.triggered.connect(lambda _, p=prov, m=mod: self._select_model(p, m))
            if prov is None:
                menu.addSeparator()
        menu.exec(self.model_selector_btn.mapToGlobal(self.model_selector_btn.rect().topLeft()))

    def _select_model(self, provider: str, model: str):
        self.controller.manager.set_session_model(provider, model)
        self.model_selector_btn.setText(self._active_model_label())
        self.status.setText(f"Model: {model or 'Auto (Split-Brain)'}")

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
        self.tray.showMessage(
            "Luna",
            "Running in tray. Say 'Luna' to talk or press Alt+Space.",
            QSystemTrayIcon.MessageIcon.Information,
            2500,
        )

    # ------------------------
    # Projects & Conversations Tree
    # ------------------------
    def _update_project_pill(self):
        ws = self.controller.manager.active_workspace
        if ws:
            self.project_pill_btn.setText(f"📁 {os.path.basename(ws) or ws} ▾")
            self.project_pill_btn.setToolTip(ws)
        else:
            self.project_pill_btn.setText("📁 No Project ▾")
            self.project_pill_btn.setToolTip("Click to select or link a project directory")

    def _show_project_menu(self):
        menu = QMenu(self)
        none_act = menu.addAction("General (No Project)")
        none_act.triggered.connect(lambda: self._select_workspace(""))

        dirs = self.controller.manager.memory_store.get_linked_directories()
        if dirs:
            menu.addSeparator()
        for entry in dirs:
            act = menu.addAction(f"📁 {entry['label']}")
            act.triggered.connect(lambda _, p=entry["path"]: self._select_workspace(p))

        menu.addSeparator()
        link_act = menu.addAction("+ Link Project Folder...")
        link_act.triggered.connect(self.link_project_folder)
        menu.exec(self.project_pill_btn.mapToGlobal(self.project_pill_btn.rect().topLeft()))

    def _select_workspace(self, path: str):
        self.controller.manager.set_active_workspace(path)
        self._update_project_pill()
        self.refresh_history_sidebar()
        self.status.setText(f"Project: {os.path.basename(path)}" if path else "Idle")

    def link_project_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Link Project Folder for Luna")
        if folder:
            norm = os.path.abspath(folder)
            self.controller.manager.memory_store.add_linked_directory(norm)
            self._select_workspace(norm)

    def unlink_selected_project(self):
        item = self.project_tree.currentItem()
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        if data.get("type") == "project" and data.get("path"):
            path = data["path"]
            self.controller.manager.memory_store.remove_linked_directory(path)
            if self.controller.manager.active_workspace and os.path.normcase(self.controller.manager.active_workspace) == os.path.normcase(path):
                self.controller.manager.set_active_workspace("")
                self._update_project_pill()
            self.refresh_history_sidebar()

    def refresh_history_sidebar(self):
        self.project_tree.clear()
        sessions = self.controller.list_sessions()
        linked_dirs = self.controller.manager.memory_store.get_linked_directories()
        active_ws = self.controller.manager.active_workspace
        cur_sid = self.controller.manager.current_session_id

        # Map sessions by normalized workspace path
        by_ws = {}
        general_sessions = []
        linked_norm = {os.path.normcase(d["path"]): d for d in linked_dirs}

        for s in sessions:
            ws = s.get("workspace_path", "")
            norm = os.path.normcase(ws) if ws else ""
            if norm and norm in linked_norm:
                by_ws.setdefault(norm, []).append(s)
            else:
                general_sessions.append(s)

        for d in linked_dirs:
            norm = os.path.normcase(d["path"])
            proj_item = QTreeWidgetItem([f"📁 {d['label']}"])
            proj_item.setToolTip(0, d["path"])
            proj_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "project", "path": d["path"]})
            self.project_tree.addTopLevelItem(proj_item)

            for s in by_ws.get(norm, []):
                child = self._add_session_tree_item(proj_item, s)
                if s["id"] == cur_sid:
                    self.project_tree.setCurrentItem(child)

            proj_item.setExpanded(True)
            if active_ws and os.path.normcase(active_ws) == norm and cur_sid not in {s["id"] for s in by_ws.get(norm, [])}:
                self.project_tree.setCurrentItem(proj_item)

        if general_sessions:
            gen_item = QTreeWidgetItem(["General"])
            gen_item.setData(0, Qt.ItemDataRole.UserRole, {"type": "project", "path": ""})
            self.project_tree.addTopLevelItem(gen_item)
            for s in general_sessions:
                child = self._add_session_tree_item(gen_item, s)
                if s["id"] == cur_sid:
                    self.project_tree.setCurrentItem(child)
            gen_item.setExpanded(True)

    def _add_session_tree_item(self, parent_item: QTreeWidgetItem, session: dict) -> QTreeWidgetItem:
        child = QTreeWidgetItem([""])
        child.setData(0, Qt.ItemDataRole.UserRole, {"type": "session", "id": session["id"], "session": session})
        child.setToolTip(0, session["title"])
        parent_item.addChild(child)

        row_widget = QWidget()
        row_widget.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(2, 1, 2, 1)
        row_layout.setSpacing(4)

        prefix = "📌 " if session.get("pinned") else ""
        title_lbl = QLabel(f"{prefix}{session['title']}")
        title_lbl.setStyleSheet("background: transparent; color: #D1D5DB; font-size: 9.5pt;")
        title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title_lbl.setMinimumWidth(0)
        title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row_layout.addWidget(title_lbl, 1)

        dots_btn = QPushButton("⋮")
        dots_btn.setObjectName("chatMenuBtn")
        dots_btn.setFixedSize(22, 22)
        dots_btn.setToolTip("Conversation options")
        dots_btn.clicked.connect(
            lambda _, s=session, b=dots_btn: self._show_session_menu(s, b.mapToGlobal(b.rect().bottomLeft()))
        )
        row_layout.addWidget(dots_btn)

        self.project_tree.setItemWidget(child, 0, row_widget)
        return child

    def _show_session_menu(self, session: dict, global_pos):
        sid = session.get("id")
        if not sid:
            return
        menu = QMenu(self)

        is_pinned = bool(session.get("pinned"))
        pin_act = menu.addAction("Unpin Conversation" if is_pinned else "Pin Conversation")
        pin_act.triggered.connect(lambda: self._toggle_pin_session(sid, not is_pinned))

        rename_act = menu.addAction("Rename...")
        rename_act.triggered.connect(lambda: self._rename_session(sid, session.get("title", "")))

        move_menu = menu.addMenu("Move to Project")
        cur_ws = os.path.normcase(session.get("workspace_path") or "") if session.get("workspace_path") else ""
        gen_act = move_menu.addAction(("✓ " if not cur_ws else "   ") + "General (No Project)")
        gen_act.triggered.connect(lambda: self._move_session_to_project(sid, ""))

        linked_dirs = self.controller.manager.memory_store.get_linked_directories()
        if linked_dirs:
            move_menu.addSeparator()
        for entry in linked_dirs:
            entry_norm = os.path.normcase(entry["path"])
            prefix = "✓ " if cur_ws == entry_norm else "   "
            act = move_menu.addAction(f"{prefix}📁 {entry['label']}")
            act.triggered.connect(lambda _, p=entry["path"]: self._move_session_to_project(sid, p))

        menu.addSeparator()
        del_act = menu.addAction("Delete Conversation")
        del_act.triggered.connect(lambda: self._delete_session_by_id(sid))

        menu.exec(global_pos)

    def _toggle_pin_session(self, sid: str, pinned: bool):
        self.controller.manager.memory_store.set_session_pinned(sid, pinned)
        self.refresh_history_sidebar()

    def _rename_session(self, sid: str, current_title: str):
        new_title, ok = QInputDialog.getText(
            self, "Rename Conversation", "Conversation title:", text=current_title
        )
        if ok and new_title.strip():
            self.controller.manager.memory_store.update_session_title(sid, new_title.strip())
            self.refresh_history_sidebar()

    def _move_session_to_project(self, sid: str, workspace_path: str):
        self.controller.manager.memory_store.set_session_workspace(sid, workspace_path)
        if sid == self.controller.manager.current_session_id:
            self.controller.manager.set_active_workspace(workspace_path)
            self._update_project_pill()
        self.refresh_history_sidebar()

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _col: int):
        self._switch_main_tab(0)
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        kind = data.get("type")
        if kind == "project":
            ws = data.get("path", "")
            self.controller.manager.set_active_workspace(ws)
            self._update_project_pill()
            self.status.setText(f"Project: {os.path.basename(ws)}" if ws else "Idle")
        elif kind == "session":
            sid = data.get("id")
            if not sid:
                return
            msgs = self.controller.load_session(sid)
            self._update_project_pill()
            self.model_selector_btn.setText(self._active_model_label())
            self._clear_chat_bubbles()
            for msg in msgs:
                self.add_message(msg["content"], msg["role"] == "user")
            self.center_stack.setCurrentIndex(1 if msgs else 0)
            self.status.setText("Idle")

    def _on_tree_context_menu(self, pos):
        item = self.project_tree.itemAt(pos)
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        menu = QMenu(self)
        if data.get("type") == "project":
            ws = data.get("path", "")
            new_act = menu.addAction("New Conversation in Project")
            new_act.triggered.connect(lambda: self._new_chat_in_project(ws))
            if ws:
                open_act = menu.addAction("Open in Explorer")
                open_act.triggered.connect(lambda: os.startfile(ws) if os.path.isdir(ws) else None)
                rm_act = menu.addAction("Unlink Project")
                rm_act.triggered.connect(lambda: (self.project_tree.setCurrentItem(item), self.unlink_selected_project()))
        elif data.get("type") == "session":
            session = data.get("session") or {"id": data.get("id"), "title": "", "workspace_path": "", "pinned": False}
            self._show_session_menu(session, self.project_tree.viewport().mapToGlobal(pos))
            return
        menu.exec(self.project_tree.viewport().mapToGlobal(pos))

    def _new_chat_in_project(self, ws: str):
        self.controller.manager.set_active_workspace(ws)
        self.start_new_chat()

    def _delete_session_by_id(self, sid: str):
        if not sid:
            return
        was_current = (sid == self.controller.manager.current_session_id)
        self.controller.delete_session(sid)
        if was_current:
            self._clear_chat_bubbles()
            self.center_stack.setCurrentIndex(0)
        self.refresh_history_sidebar()

    def _clear_chat_bubbles(self):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _switch_main_tab(self, index: int):
        self.main_stack.setCurrentIndex(index)
        self.downloads_btn.setChecked(index == 1)
        self.image_gen_btn.setChecked(index == 2)
        self.video_gen_btn.setChecked(index == 3)

    def open_downloads_tab(self):
        self._switch_main_tab(1)
        self.status.setText("Media Downloader")
        self.download_tab.url_input.setFocus()

    def open_image_gen_tab(self):
        self._switch_main_tab(2)
        self.status.setText("Image Generation")
        self.image_gen_tab.refresh_models()
        self.image_gen_tab.prompt_input.setFocus()

    def open_video_gen_tab(self):
        self._switch_main_tab(3)
        self.status.setText("Video Generation")
        self.video_gen_tab.refresh_models()
        self.video_gen_tab.prompt_input.setFocus()

    def _send_image_to_video(self, image_path: str):
        self.video_gen_tab.set_start_image(image_path)
        self.open_video_gen_tab()

    def start_new_chat(self):
        self._switch_main_tab(0)
        self.controller.new_chat()
        self._clear_chat_bubbles()
        self.welcome_label.setText(self._welcome_text())
        self.center_stack.setCurrentIndex(0)
        self._update_project_pill()
        self.model_selector_btn.setText(self._active_model_label())
        self.refresh_history_sidebar()
        self.status.setText("New Conversation")

    # ------------------------
    # Settings & Notifications
    # ------------------------
    def open_settings(self, initial_tab: int = 0):
        voice, device, use_cloning, voice_sample = self.controller.get_voice_settings()
        dlg = SettingsDialog(
            voice,
            device,
            use_cloning=use_cloning,
            voice_sample=voice_sample,
            memory_store=self.controller.manager.memory_store,
            parent=self,
        )
        if 0 <= initial_tab < dlg.tabs.count():
            dlg.tabs.setCurrentIndex(initial_tab)
        if dlg.exec():
            vals = dlg.get_values()
            self.controller.apply_settings(
                vals["voice_choice"],
                vals["device"],
                vals["conversation_model"],
            )
            self.welcome_label.setText(self._welcome_text())
            self.model_selector_btn.setText(self._active_model_label())
            self.download_tab.sync_settings_from_store()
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
    # Typing Bubble & File Attach
    # ------------------------
    def show_typing(self):
        self.center_stack.setCurrentIndex(1)
        self.typing_bubble = ChatBubble("__typing__", False)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self.typing_bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def remove_typing(self):
        if hasattr(self, "typing_bubble") and self.typing_bubble is not None:
            self.typing_bubble.setParent(None)
            self.typing_bubble.deleteLater()
            self.typing_bubble = None

    def attach_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Attach File for Luna",
            self.controller.manager.active_workspace or "",
            "All Supported (*.*);;Documents (*.txt *.md *.pdf *.csv *.json);;Images (*.png *.jpg *.jpeg *.webp);;Code (*.py *.js *.ts *.html)",
        )
        if path:
            self._attached_file = path
            self.attach_label.setText(f"Attached: {os.path.basename(path)}")

    # ------------------------
    # TEXT INPUT & STOP (THREADING)
    # ------------------------
    def _set_processing(self, active: bool):
        self._is_processing = active
        if active:
            self.send_btn.setText("■ Stop")
            self.send_btn.setStyleSheet("background-color: #DC2626; color: #FFFFFF; border-radius: 8px; padding: 5px 12px;")
        else:
            self.send_btn.setText("→")
            self.send_btn.setStyleSheet("")

    def on_send_or_stop(self):
        if self._is_processing:
            self.cancel_processing()
        else:
            self.handle_text()

    def cancel_processing(self):
        self._cancelled = True
        self._active_voice_conversation = False
        if hasattr(self, "worker") and self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
        if hasattr(self, "voice_worker") and self.voice_worker is not None and self.voice_worker.isRunning():
            self.voice_worker.cancel()
        self.controller.stop_speaking()
        self.remove_typing()
        self._stream_bubble = None
        self.mic_btn.setEnabled(True)
        self._set_processing(False)
        self.pill.hide()
        self.status.setText("Stopped")

    def _on_step_updated(self, msg: str):
        if self._cancelled:
            return
        if hasattr(self, "typing_bubble") and self.typing_bubble is not None:
            self.typing_bubble.label.setText(msg)
            self.chat_container.adjustSize()
            self.scroll_to_bottom()
            self.status.setText("Working...")
        else:
            self.status.setText(msg)
        if self._in_tray_mode() and self._active_voice_conversation:
            self.pill.show_pill(msg, "#3B82F6")

    def _on_approval_requested(self, worker_obj, tool_name: str, args: dict, tier: int, description: str):
        if self._cancelled:
            worker_obj.provide_approval(False)
            return
        self.status.setText(f"Approval required: {tool_name}")
        box = QMessageBox(self)
        box.setWindowTitle("Luna Action Approval")
        box.setIcon(QMessageBox.Icon.Warning if tier >= 3 else QMessageBox.Icon.Question)
        box.setText(f"Luna wants to perform a Tier {tier} action:")
        box.setInformativeText(description)
        approve_btn = box.addButton("Approve", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Deny", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        worker_obj.provide_approval(box.clickedButton() == approve_btn)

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
        self.attach_label.setText("")

        self._cancelled = False
        self._set_processing(True)
        self.status.setText("Thinking...")
        self.show_typing()

        self.worker = Worker(self.controller, text or "Analyze this file.", attachment_path=attachment)
        self.worker.step_updated.connect(self._on_step_updated)
        self.worker.approval_requested.connect(
            lambda t, a, tier, desc, w=self.worker: self._on_approval_requested(w, t, a, tier, desc)
        )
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
        self.attach_label.setText("")

        self.voice_worker = VoiceWorker(self.controller, attachment_path=attachment)
        self.voice_worker.user_text_ready.connect(self._on_voice_user_text)
        self.voice_worker.chunk_received.connect(self._on_voice_chunk)
        self.voice_worker.step_updated.connect(self._on_step_updated)
        self.voice_worker.approval_requested.connect(
            lambda t, a, tier, desc, w=self.voice_worker: self._on_approval_requested(w, t, a, tier, desc)
        )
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
    # RESPONSE & MESSAGE HANDLERS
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

    def typewriter_effect(self, text):
        self.center_stack.setCurrentIndex(1)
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

    def add_message(self, text, is_user):
        self.center_stack.setCurrentIndex(1)
        bubble = ChatBubble(text, is_user)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def scroll_to_bottom(self):
        QTimer.singleShot(0, self._do_scroll)

    def _do_scroll(self):
        scrollbar = self.scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
