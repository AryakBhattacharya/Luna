import os
import re
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QPlainTextEdit, QPushButton,
    QLabel, QHBoxLayout, QScrollArea, QSystemTrayIcon, QMenu,
    QFileDialog, QFrame, QMessageBox, QTreeWidget, QTreeWidgetItem,
    QStackedWidget, QInputDialog, QSizePolicy, QButtonGroup, QLineEdit
)
from PyQt6.QtCore import QTimer, pyqtSignal, Qt, QSize, QSettings
from PyQt6.QtGui import QAction, QKeySequence, QPixmap, QShortcut

from engine.tools.timer_tool import TimerTool
from services.media_controller import IntentResult, MediaController, classify_media_intent
from services.media_job_store import ACTIVE_JOB_STATES
from ui.controller import UIController
from ui.components.agent_tab import AgentTab
from ui.components.chat_bubble import ChatBubble
from ui.components.chat_media_card import ChatMediaCard
from ui.components.command_palette import CommandPalette
from ui.components.composer_menu import show_composer_plus_menu
from ui.components.download_tab import MediaDownloaderTab
from ui.components.evolution_dashboard import EvolutionDashboardWorkspace
from ui.components.floating_pill import FloatingPill
from ui.components.voice_orb import OrbState
from ui.components.voice_stage import VoiceStageWorkspace
from engine.evolution_dashboard_service import EvolutionDashboardService
from ui.components.generation_center import GenerationCenterDialog
from ui.components.image_gen_tab import ImageGenTab
from ui.components.luna_logo import LunaLogoWidget, create_luna_icon
from ui.components.mic_button import MicButton
from ui.components.settings_dialog import SettingsDialog
from ui.components.video_gen_tab import VideoGenTab
from ui.components.workspaces import (
    HomeWorkspace, AgentsWorkspace, WorkflowsWorkspace, KnowledgeWorkspace,
    ToolsWorkspace, ResearchWorkspace, RunsWorkspace, SettingsWorkspace
)
from ui.worker import Worker, VoiceWorker, VoiceWarmupWorker, WakeWordWorker, ProactiveReminderWorker, MediaJobWorker


class ResponsiveStack(QStackedWidget):
    """QStackedWidget that does not lock the window to the largest hidden page's minimumSizeHint."""

    def minimumSizeHint(self) -> QSize:
        return QSize(180, 180)

    def sizeHint(self) -> QSize:
        return QSize(640, 480)


class ChatInputEdit(QPlainTextEdit):
    """Multi-line chat composer input: Enter sends, Shift+Enter inserts a newline, supports file drop."""

    returnPressed = pyqtSignal()
    file_dropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chatInput")
        self.setPlaceholderText("Message Luna... (Shift+Enter for new line, Alt+Space to toggle)")
        self.setAcceptDrops(True)
        self.setMinimumHeight(34)
        self.setMaximumHeight(120)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.textChanged.connect(self._adjust_height)
        self._adjust_height()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    self.file_dropped.emit(url.toLocalFile())
                    event.acceptProposedAction()
                    return
        super().dropEvent(event)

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

    NAV_ITEMS = [
        ("home", "⌂", "Home"),
        ("evolution", "🧬", "Luna Profile"),
        ("agents", "🤖", "Agents"),
        ("workflows", "⚡", "Workflows"),
        ("knowledge", "📚", "Knowledge"),
        ("research", "🔎", "Research"),
        ("tools", "🛠", "Tools"),
        ("runs", "▶", "Runs"),
        ("settings", "⚙", "Settings"),
    ]

    _STACK_KEYS = [
        "home", "chat", "evolution", "agents", "workflows",
        "knowledge", "research", "tools", "runs", "settings",
    ]

    def __init__(self):
        super().__init__()

        self.controller = UIController()
        self._active_voice_conversation = False
        self._silence_streak = 0
        self._attached_file = None
        self._stream_bubble = None
        self._is_processing = False
        self._cancelled = False
        self._sidebar_compact = False
        self._sidebar_user_hidden = False

        self.media_controller = MediaController()
        self.media_controller.job_store.recover_interrupted_jobs()
        self._active_media_project_id = ""
        self._last_generated_image_path = ""
        self._last_image_style = ""
        self._last_image_instruction = ""
        self._chat_mode = "chat"
        self._thinking_enabled = False
        self._media_workers: dict[str, MediaJobWorker] = {}
        self._media_cards: dict[str, ChatMediaCard] = {}
        self._gen_center: GenerationCenterDialog | None = None

        self.pill = FloatingPill()
        self.pill.clicked.connect(self.toggle_visibility)

        from audio.wake_word_config import load_wake_word_config
        self._wake_cfg = load_wake_word_config()
        start_paused = not (self._wake_cfg.enabled and self._wake_cfg.auto_start)
        self.wake_worker = WakeWordWorker(start_paused=start_paused)
        self.wake_worker.wake_detected.connect(self.on_wake_detected)
        self.wake_worker.start()
        if QApplication.instance() is not None:
            QApplication.instance().aboutToQuit.connect(self.wake_worker.stop)

        self.setWindowTitle("Luna")
        self.setWindowIcon(create_luna_icon(64))
        self.setMinimumSize(360, 420)
        self._exiting = False
        self._settings_store = QSettings("Luna", "LunaDesktop")
        self._resize_save_timer = QTimer(self)
        self._resize_save_timer.setSingleShot(True)
        self._resize_save_timer.timeout.connect(self._flush_window_size)

        self._responsive_timer = QTimer(self)
        self._responsive_timer.setSingleShot(True)
        self._responsive_timer.timeout.connect(self._apply_responsive_layout)

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # =========================================================
        # LEFT SIDEBAR: Brand | 9 Workspaces | Projects Tree
        # =========================================================
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setMinimumWidth(56)
        self.sidebar.setMaximumWidth(236)
        self.sidebar.setFixedWidth(226)
        sb_layout = QVBoxLayout(self.sidebar)
        sb_layout.setContentsMargins(10, 12, 10, 12)
        sb_layout.setSpacing(6)

        # Brand Header + Hamburger Toggle
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 2, 4, 8)
        brand_row.setSpacing(8)
        self.brand_logo = LunaLogoWidget(size=30, glow=True)
        brand_row.addWidget(self.brand_logo)
        self.brand_title = QLabel("LUNA")
        self.brand_title.setStyleSheet(
            "font-size: 12pt; font-weight: 700; letter-spacing: 3px; color: #F4F3FA; background: transparent;"
        )
        brand_row.addWidget(self.brand_title)
        brand_row.addStretch()

        self.sidebar_btn = QPushButton("☰")
        self.sidebar_btn.setObjectName("iconBtn")
        self.sidebar_btn.setToolTip("Collapse / Expand Sidebar")
        self.sidebar_btn.setFixedSize(28, 28)
        self.sidebar_btn.clicked.connect(self._toggle_sidebar)
        brand_row.addWidget(self.sidebar_btn)
        sb_layout.addLayout(brand_row)

        # Primary Navigation (9 Workspaces)
        self._nav_group = QButtonGroup(self)
        self._nav_buttons = {}
        for idx, (key, icon, label) in enumerate(self.NAV_ITEMS):
            btn = QPushButton(f"{icon}  {label}")
            btn.setObjectName("sidebarNavBtn")
            btn.setCheckable(True)
            btn.setToolTip(label)
            btn.setMinimumHeight(34)
            btn.clicked.connect(lambda _, k=key: self.navigate_to(k))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons[key] = (btn, icon, label)
            sb_layout.addWidget(btn)

        # Projects & Conversations section
        self.proj_section = QWidget()
        self.proj_section.setStyleSheet("background: transparent;")
        ps_l = QVBoxLayout(self.proj_section)
        ps_l.setContentsMargins(0, 8, 0, 0)
        ps_l.setSpacing(6)

        proj_hdr = QHBoxLayout()
        proj_hdr.setContentsMargins(4, 2, 2, 0)
        proj_lbl = QLabel("Projects & Chats")
        proj_lbl.setStyleSheet("color: #A6A8BC; font-weight: 600; font-size: 8.5pt; background: transparent;")
        proj_hdr.addWidget(proj_lbl)
        proj_hdr.addStretch()

        self.search_toggle_btn = QPushButton("🔍")
        self.search_toggle_btn.setObjectName("iconBtn")
        self.search_toggle_btn.setFixedSize(24, 24)
        self.search_toggle_btn.setToolTip("Search Conversations")
        self.search_toggle_btn.clicked.connect(self._toggle_sidebar_search)
        proj_hdr.addWidget(self.search_toggle_btn)

        self.add_project_btn = QPushButton("+")
        self.add_project_btn.setObjectName("iconBtn")
        self.add_project_btn.setFixedSize(24, 24)
        self.add_project_btn.setToolTip("Link Project Folder (Ctrl+Shift+N)")
        self.add_project_btn.clicked.connect(self.link_project_folder)
        proj_hdr.addWidget(self.add_project_btn)

        self.remove_project_btn = QPushButton("−")
        self.remove_project_btn.setObjectName("iconBtn")
        self.remove_project_btn.setFixedSize(24, 24)
        self.remove_project_btn.setToolTip("Unlink Selected Project")
        self.remove_project_btn.clicked.connect(self.unlink_selected_project)
        proj_hdr.addWidget(self.remove_project_btn)
        ps_l.addLayout(proj_hdr)

        self.sidebar_search_input = QLineEdit()
        self.sidebar_search_input.setPlaceholderText("Search conversations...")
        self.sidebar_search_input.setClearButtonEnabled(True)
        self.sidebar_search_input.textChanged.connect(lambda _: self.refresh_history_sidebar())
        self.sidebar_search_input.installEventFilter(self)
        self.sidebar_search_input.hide()
        ps_l.addWidget(self.sidebar_search_input)

        self.project_tree = QTreeWidget()
        self.project_tree.setObjectName("projectTree")
        self.project_tree.setHeaderHidden(True)
        self.project_tree.setIndentation(12)
        self.project_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.project_tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        self.project_tree.itemClicked.connect(self._on_tree_item_clicked)
        ps_l.addWidget(self.project_tree, 1)

        self.new_project_btn = QPushButton("+  New Project")
        self.new_project_btn.setObjectName("newChatBtn")
        self.new_project_btn.clicked.connect(self.link_project_folder)
        ps_l.addWidget(self.new_project_btn)

        sb_layout.addWidget(self.proj_section, 1)
        root_layout.addWidget(self.sidebar)

        # =========================================================
        # CENTER COLUMN: Global Top Bar + Responsive Workspace Stack
        # =========================================================
        center_col = QWidget()
        center_col.setMinimumWidth(200)
        center_layout = QVBoxLayout(center_col)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        # Top Bar (cleaner header — hamburger now lives in the sidebar)
        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(46)
        tb_l = QHBoxLayout(top_bar)
        tb_l.setContentsMargins(14, 6, 12, 6)
        tb_l.setSpacing(10)

        self.breadcrumb_lbl = QLabel("Home")
        self.breadcrumb_lbl.setStyleSheet("font-size: 10.5pt; font-weight: 600; color: #F4F3FA; background: transparent;")
        tb_l.addWidget(self.breadcrumb_lbl)

        tb_l.addStretch()

        self.cmd_btn = QPushButton("Search or jump...  Ctrl+K")
        self.cmd_btn.setObjectName("cmdTriggerBtn")
        self.cmd_btn.setMinimumWidth(140)
        self.cmd_btn.setMaximumWidth(240)
        self.cmd_btn.clicked.connect(self.open_command_palette)
        tb_l.addWidget(self.cmd_btn)

        self.status = QLabel("Idle")
        self.status.setObjectName("statusChip")
        tb_l.addWidget(self.status)

        self.jobs_btn = QPushButton("⚡ Jobs")
        self.jobs_btn.setObjectName("cmdTriggerBtn")
        self.jobs_btn.setToolTip("Open Generation Center (active, completed, and failed media jobs)")
        self.jobs_btn.clicked.connect(self.open_generation_center)
        tb_l.addWidget(self.jobs_btn)

        self.macros_btn = QPushButton("⌘ Macros")
        self.macros_btn.setObjectName("cmdTriggerBtn")
        self.macros_btn.setToolTip("Run enabled quick macros")
        self.macros_btn.clicked.connect(self._show_macros_menu)
        tb_l.addWidget(self.macros_btn)

        self.inspector_btn = QPushButton("◫")
        self.inspector_btn.setObjectName("iconBtn")
        self.inspector_btn.setCheckable(True)
        self.inspector_btn.setFixedSize(32, 32)
        self.inspector_btn.setToolTip("Toggle Context Inspector")
        self.inspector_btn.clicked.connect(self._toggle_inspector)
        tb_l.addWidget(self.inspector_btn)

        center_layout.addWidget(top_bar)

        # Workspace + Optional Right Inspector row
        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)

        self.main_stack = ResponsiveStack()
        self._build_workspaces()
        body_row.addWidget(self.main_stack, 1)

        # Collapsible Right Inspector
        self.right_inspector = QFrame()
        self.right_inspector.setObjectName("rightInspector")
        self.right_inspector.setFixedWidth(250)
        self.right_inspector.setVisible(False)
        ri_l = QVBoxLayout(self.right_inspector)
        ri_l.setContentsMargins(14, 14, 14, 14)
        ri_l.setSpacing(10)

        ri_hdr = QLabel("Context Inspector")
        ri_hdr.setStyleSheet("font-size: 10.5pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        ri_l.addWidget(ri_hdr)

        self.inspector_proj_lbl = QLabel("Project: General (None)")
        self.inspector_proj_lbl.setWordWrap(True)
        self.inspector_proj_lbl.setStyleSheet("color: #C4B5FD; font-size: 9pt; background: transparent;")
        ri_l.addWidget(self.inspector_proj_lbl)

        self.inspector_model_lbl = QLabel("Model: Auto (Split-Brain)")
        self.inspector_model_lbl.setWordWrap(True)
        self.inspector_model_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
        ri_l.addWidget(self.inspector_model_lbl)

        self.inspector_attach_lbl = QLabel("Attachments: None")
        self.inspector_attach_lbl.setWordWrap(True)
        self.inspector_attach_lbl.setStyleSheet("color: #A6A8BC; font-size: 9pt; background: transparent;")
        ri_l.addWidget(self.inspector_attach_lbl)

        ri_new_chat = QPushButton("+ New Chat")
        ri_new_chat.setObjectName("secondaryBtn")
        ri_new_chat.clicked.connect(self.start_new_chat)
        ri_l.addWidget(ri_new_chat)

        ri_runs = QPushButton("View Active Runs")
        ri_runs.setObjectName("secondaryBtn")
        ri_runs.clicked.connect(lambda: self.navigate_to("runs"))
        ri_l.addWidget(ri_runs)

        ri_l.addStretch()
        body_row.addWidget(self.right_inspector)

        center_layout.addLayout(body_row, 1)
        root_layout.addWidget(center_col, 1)

        # Shortcuts
        QShortcut(QKeySequence("Escape"), self).activated.connect(self.controller.stop_speaking)
        QShortcut(QKeySequence("Ctrl+K"), self).activated.connect(self.open_command_palette)
        QShortcut(QKeySequence("Ctrl+N"), self).activated.connect(self.start_new_chat)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self).activated.connect(self.link_project_folder)
        QShortcut(QKeySequence("Ctrl+,"), self).activated.connect(lambda: self.navigate_to("settings"))

        # Timer & proactive calendar notifications
        self.timer_finished_signal.connect(self._on_timer_finished)
        TimerTool.set_completion_callback(lambda msg: self.timer_finished_signal.emit(msg))

        self.reminder_worker = ProactiveReminderWorker(interval_seconds=300)
        self.reminder_worker.reminder_signal.connect(self._on_proactive_reminder)
        self.reminder_worker.start()

        from services.scheduler_service import SchedulerService
        self._scheduler_service = SchedulerService(self.controller.manager.memory_store)
        self._scheduler_timer = QTimer(self)
        self._scheduler_timer.timeout.connect(self._on_scheduler_tick)
        self._scheduler_timer.start(30_000)

        self._companion_timer = QTimer(self)
        self._companion_timer.timeout.connect(self._check_companion_proactivity)
        self._companion_timer.start(60_000)

        self._init_tray()
        from ui.components.media_lightbox import InAppMediaOverlay
        self.media_overlay = InAppMediaOverlay(self)
        self._update_project_pill()
        self.refresh_history_sidebar()
        self._restore_window_state()

    def _build_workspaces(self):
        # 0: Home
        self.home_ws = HomeWorkspace()
        self.home_ws.update_greeting(self._profile_name())
        self.home_ws.model_btn.setText(self._active_model_label())
        self.home_ws.navigate_requested.connect(self.navigate_to)
        self.home_ws.prompt_submitted.connect(self._send_from_home)
        self.home_ws.mic_requested.connect(self.on_speak_from_home)
        self.home_ws.attach_requested.connect(self.attach_file)
        self.home_ws.plus_menu_requested.connect(self._open_plus_menu)
        self.home_ws.think_toggled.connect(self._set_thinking_enabled)
        self.home_ws.mode_cleared.connect(lambda: self._set_chat_mode("chat"))
        self.home_ws.model_menu_requested.connect(self._show_model_menu)
        self.home_ws.quick_action_requested.connect(self._handle_quick_action)
        self.home_ws.incognito_toggled.connect(self._toggle_incognito_mode)
        self.home_ws.new_chat_requested.connect(self._start_new_chat_from_home)
        QShortcut(QKeySequence("Ctrl+U"), self, activated=self.attach_file)
        self.main_stack.addWidget(self.home_ws)

        # 1: Chat (contains regular chat view at index 0, dedicated voice mode at index 1)
        chat_pane = QWidget()
        chat_pane_layout = QVBoxLayout(chat_pane)
        chat_pane_layout.setContentsMargins(0, 0, 0, 0)
        chat_pane_layout.setSpacing(0)

        self.chat_mode_stack = ResponsiveStack()
        chat_pane_layout.addWidget(self.chat_mode_stack, 1)

        self.chat_regular_widget = QWidget()
        chat_regular_layout = QVBoxLayout(self.chat_regular_widget)
        chat_regular_layout.setContentsMargins(16, 12, 16, 14)
        chat_regular_layout.setSpacing(10)

        chat_top = QHBoxLayout()
        self.chat_model_top_btn = QPushButton(self._active_model_label())
        self.chat_model_top_btn.setObjectName("modelSelectorBtn")
        self.chat_model_top_btn.clicked.connect(lambda: self._show_model_menu(self.chat_model_top_btn))
        chat_top.addWidget(self.chat_model_top_btn)

        self.new_chat_top_btn = QPushButton("+ New Chat")
        self.new_chat_top_btn.setObjectName("secondaryBtn")
        self.new_chat_top_btn.clicked.connect(self.start_new_chat)
        chat_top.addWidget(self.new_chat_top_btn)

        self.incognito_btn = QPushButton("🕶 Temporary")
        self.incognito_btn.setObjectName("pillTabBtn")
        self.incognito_btn.setCheckable(True)
        self.incognito_btn.setToolTip("Temporary Chat: conversations are not saved to memory or history")
        self.incognito_btn.toggled.connect(self._toggle_incognito_mode)
        chat_top.addWidget(self.incognito_btn)
        chat_top.addStretch()
        chat_regular_layout.addLayout(chat_top)

        self.center_stack = ResponsiveStack()

        welcome_widget = QWidget()
        w_layout = QVBoxLayout(welcome_widget)
        w_layout.addStretch()
        w_logo = LunaLogoWidget(size=48, glow=True)
        w_layout.addWidget(w_logo, 0, Qt.AlignmentFlag.AlignHCenter)
        self.welcome_label = QLabel(self._welcome_text())
        self.welcome_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_label.setWordWrap(True)
        self.welcome_label.setStyleSheet("font-size: 15pt; font-weight: 600; color: #F4F3FA; margin-top: 8px;")
        w_layout.addWidget(self.welcome_label)
        self.welcome_sub = QLabel("Link a project folder or ask Luna to run a task.")
        self.welcome_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_sub.setWordWrap(True)
        self.welcome_sub.setStyleSheet("font-size: 9.5pt; color: #A6A8BC; margin-top: 4px;")
        w_layout.addWidget(self.welcome_sub)
        w_layout.addStretch()
        self.center_stack.addWidget(welcome_widget)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumSize(0, 0)
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch()
        self.scroll.setWidget(self.chat_container)
        self.center_stack.addWidget(self.scroll)

        self.center_stack.setCurrentIndex(0)
        chat_regular_layout.addWidget(self.center_stack, 1)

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

        self.attach_preview = QFrame()
        self.attach_preview.setStyleSheet(
            "QFrame { background-color: #171B2B; border: 1px solid #30344A; border-radius: 8px; }"
        )
        ap_l = QHBoxLayout(self.attach_preview)
        ap_l.setContentsMargins(6, 4, 6, 4)
        ap_l.setSpacing(8)

        self.attach_thumb = QLabel()
        self.attach_thumb.setFixedSize(36, 36)
        self.attach_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.attach_thumb.setStyleSheet(
            "background-color: #20253A; color: #C4B5FD; border: none; border-radius: 6px; "
            "font-size: 7.5pt; font-weight: 700;"
        )
        ap_l.addWidget(self.attach_thumb)

        self.attach_label = QLabel("")
        self.attach_label.setStyleSheet("color: #E2E0F5; font-size: 8.5pt; border: none; background: transparent;")
        ap_l.addWidget(self.attach_label)

        self.attach_clear_btn = QPushButton("✕")
        self.attach_clear_btn.setFixedSize(20, 20)
        self.attach_clear_btn.setToolTip("Remove attachment")
        self.attach_clear_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #A6A8BC; border: none; font-size: 9pt; border-radius: 4px; }"
            "QPushButton:hover { background: #252A3F; color: #F4F3FA; }"
        )
        self.attach_clear_btn.clicked.connect(self._clear_attachment)
        ap_l.addWidget(self.attach_clear_btn)

        self.attach_preview.hide()
        pill_row.addWidget(self.attach_preview)
        pill_row.addStretch()
        comp_layout.addLayout(pill_row)

        self.input = ChatInputEdit()
        self.input.file_dropped.connect(self._attach_file_path)
        comp_layout.addWidget(self.input)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)

        self.upload_btn = QPushButton("+")
        self.upload_btn.setObjectName("iconBtn")
        self.upload_btn.setFixedSize(30, 30)
        self.upload_btn.setToolTip("More options (attach, image, video, thinking)")
        self.upload_btn.clicked.connect(lambda: self._open_plus_menu(self.upload_btn))
        toolbar.addWidget(self.upload_btn)

        self.model_selector_btn = QPushButton(self._active_model_label())
        self.model_selector_btn.setObjectName("modelSelectorBtn")
        self.model_selector_btn.setToolTip("Select a unified model or Auto split-brain routing")
        self.model_selector_btn.clicked.connect(lambda: self._show_model_menu(self.model_selector_btn))
        toolbar.addWidget(self.model_selector_btn)

        self.mode_pill_btn = QPushButton("")
        self.mode_pill_btn.setObjectName("modePillBtn")
        self.mode_pill_btn.setToolTip("Click to return to normal chat")
        self.mode_pill_btn.hide()
        self.mode_pill_btn.clicked.connect(lambda: self._set_chat_mode("chat"))
        toolbar.addWidget(self.mode_pill_btn)

        toolbar.addStretch()

        self.think_btn = QPushButton("🧠 Think")
        self.think_btn.setObjectName("thinkPillBtn")
        self.think_btn.setCheckable(True)
        self.think_btn.setToolTip("Toggle detailed thinking (reasoning_effort: high)")
        self.think_btn.clicked.connect(self._set_thinking_enabled)
        toolbar.addWidget(self.think_btn)

        self.mic_btn = MicButton()
        self.mic_btn.setFixedSize(32, 32)
        self.mic_btn.clicked.connect(self.on_mic_clicked)
        toolbar.addWidget(self.mic_btn)

        self.send_btn = QPushButton("→")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedSize(36, 30)
        self.send_btn.clicked.connect(self.on_send_or_stop)
        toolbar.addWidget(self.send_btn)

        self.voice_mode_btn = QPushButton("✦")
        self.voice_mode_btn.setObjectName("voiceModeBtn")
        self.voice_mode_btn.setFixedSize(34, 30)
        self.voice_mode_btn.setToolTip("Start Voice")
        self.voice_mode_btn.setStyleSheet(
            "QPushButton { background-color: #A78BFA; color: #080A12; border-radius: 15px; font-weight: 700; }"
            "QPushButton:hover { background-color: #C4B5FD; }"
        )
        self.voice_mode_btn.clicked.connect(self._toggle_voice_mode)
        toolbar.addWidget(self.voice_mode_btn)

        self.input.returnPressed.connect(self.handle_text)
        comp_layout.addLayout(toolbar)
        chat_regular_layout.addWidget(composer)
        self.chat_mode_stack.addWidget(self.chat_regular_widget)

        # Dedicated Full Voice Mode Workspace (chat_mode_stack index 1)
        cc_pref = self._load_voice_cc_preference()
        self.voice_stage_ws = VoiceStageWorkspace(
            audio_analyzer=self.controller.audio_analyzer,
            embedded=False,
            cc_enabled=cc_pref,
            parent=self,
        )
        self.voice_stage_ws.set_voice_profile_name(
            self.controller.get_voice_settings()[0].replace("profile:", "")
        )
        self.voice_stage_ws.talk_requested.connect(self._on_voice_stage_talk)
        self.voice_stage_ws.stop_requested.connect(self._exit_voice_mode)
        self.voice_stage_ws.mute_toggled.connect(self._on_voice_mute_toggled)
        self.voice_stage_ws.cc_toggled.connect(self._on_voice_cc_toggled)
        self.voice_stage_ws.settings_requested.connect(lambda: self.open_settings(initial_tab=0))
        self.chat_mode_stack.addWidget(self.voice_stage_ws)
        self.chat_mode_stack.setCurrentIndex(0)

        self.main_stack.addWidget(chat_pane)

        # 2: Evolution Dashboard
        self.evolution_service = EvolutionDashboardService(self.controller.manager)
        self.evolution_ws = EvolutionDashboardWorkspace(self.evolution_service, parent=self)
        self.main_stack.addWidget(self.evolution_ws)

        # 2: Agents
        self.agent_tab = AgentTab(self.controller, self._on_approval_requested, self)
        self.agent_tab.status_changed.connect(self._set_status)
        self.agent_tab.history_updated.connect(self.refresh_history_sidebar)
        self.agent_tab.workspace_changed.connect(self._select_workspace)
        self.agents_ws = AgentsWorkspace(self.agent_tab, self)
        self.agents_ws.run_agent_requested.connect(self._run_prompt_in_runs)
        self.main_stack.addWidget(self.agents_ws)

        # 3: Workflows
        self.workflows_ws = WorkflowsWorkspace(self.controller.manager.memory_store, self)
        self.workflows_ws.run_workflow_requested.connect(
            lambda name, steps: self._run_prompt_in_runs(name, f"Execute workflow '{name}' with steps: {steps}")
        )
        self.main_stack.addWidget(self.workflows_ws)

        # 4: Knowledge
        self.knowledge_ws = KnowledgeWorkspace(self.controller.manager.memory_store, self)
        self.main_stack.addWidget(self.knowledge_ws)

        # 5: Research
        self.research_ws = ResearchWorkspace(self)
        self.research_ws.research_submitted.connect(self._start_deep_research)
        self.main_stack.addWidget(self.research_ws)

        # 6: Tools (embeds MediaDownloaderTab, ImageGenTab, VideoGenTab)
        self.download_tab = MediaDownloaderTab(self)
        self.download_tab.status_changed.connect(self._set_status)
        self.download_tab.open_accounts_requested.connect(lambda: self.open_settings(initial_tab=3))

        self.image_gen_tab = ImageGenTab(self)
        self.image_gen_tab.status_changed.connect(self._set_status)
        self.image_gen_tab.send_to_video_requested.connect(self._send_image_to_video)

        self.video_gen_tab = VideoGenTab(self)
        self.video_gen_tab.status_changed.connect(self._set_status)

        self.tools_ws = ToolsWorkspace(self.download_tab, self.image_gen_tab, self.video_gen_tab, self)
        self.tools_ws.open_settings_requested.connect(self.open_settings)
        self.main_stack.addWidget(self.tools_ws)

        # 7: Runs
        self.runs_ws = RunsWorkspace(self)
        self.runs_ws.cancel_requested.connect(self.cancel_processing)
        self.main_stack.addWidget(self.runs_ws)

        # 8: Settings (Unified)
        self.settings_ws = SettingsWorkspace(self.controller, self)
        self.settings_ws.settings_applied.connect(self._on_unified_settings_applied)
        self.settings_ws.profile_saved.connect(self._refresh_profile_ui)
        self.settings_ws.macros_changed.connect(self._register_macro_shortcuts)
        self.settings_ws.macro_triggered.connect(self._execute_macro_action)
        self.main_stack.addWidget(self.settings_ws)

        self._macro_shortcuts: list[QShortcut] = []
        self._register_macro_shortcuts()

        self._page_keys = list(self._STACK_KEYS)

    # ------------------------
    # Navigation, Layout & Persistence
    # ------------------------
    def navigate_to(self, key: str):
        if key not in self._page_keys:
            return
        idx = self._page_keys.index(key)
        self.main_stack.setCurrentIndex(idx)
        if key in self._nav_buttons:
            btn, _, label = self._nav_buttons[key]
            btn.setChecked(True)
            self.breadcrumb_lbl.setText(label)
        else:
            if "home" in self._nav_buttons:
                self._nav_buttons["home"][0].setChecked(True)
            self.breadcrumb_lbl.setText("Chat")
        if key == "chat":
            self._update_chat_breadcrumb()
        self._settings_store.setValue("last_workspace", key)
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_stage_active(
                key == "chat" and self.is_voice_mode_active()
            )
        if key == "knowledge":
            self.knowledge_ws.refresh()
        elif key == "home":
            self.home_ws.update_greeting(self._profile_name())
        elif key == "evolution":
            self.evolution_ws.refresh()

    def _set_sidebar_compact(self, compact: bool):
        self._sidebar_compact = compact
        if compact:
            self.sidebar.setFixedWidth(58)
            self.brand_logo.setVisible(False)
            self.brand_title.setVisible(False)
            self.proj_section.setVisible(False)
            for _k, (btn, icon, _lbl) in self._nav_buttons.items():
                btn.setText(icon)
        else:
            self.sidebar.setFixedWidth(226)
            self.brand_logo.setVisible(True)
            self.brand_title.setVisible(True)
            self.proj_section.setVisible(True)
            for _k, (btn, icon, lbl) in self._nav_buttons.items():
                btn.setText(f"{icon}  {lbl}")

    def _toggle_sidebar(self):
        self._sidebar_user_hidden = not self._sidebar_compact
        self._set_sidebar_compact(self._sidebar_user_hidden)

    def _toggle_sidebar_search(self):
        if self.sidebar_search_input.isVisible():
            self._collapse_sidebar_search(clear=False)
        else:
            self.sidebar_search_input.show()
            self.sidebar_search_input.setFocus()

    def _collapse_sidebar_search(self, clear: bool = False):
        if clear:
            self.sidebar_search_input.clear()
        if not self.sidebar_search_input.text().strip():
            self.sidebar_search_input.hide()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "sidebar_search_input", None):
            from PyQt6.QtCore import QEvent
            if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self._collapse_sidebar_search(clear=True)
                return True
            if event.type() == QEvent.Type.FocusOut:
                QTimer.singleShot(120, lambda: self._collapse_sidebar_search(clear=False))
        return super().eventFilter(obj, event)

    def _toggle_inspector(self):
        vis = not self.right_inspector.isVisible()
        self.right_inspector.setVisible(vis)
        self.inspector_btn.setChecked(vis)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "media_overlay") and self.media_overlay.isVisible():
            self.media_overlay.setGeometry(self.rect())
        # Debounce responsive collapse & QSettings registry writes so drag-resizing stays smooth
        self._responsive_timer.start(40)
        if not self.isMaximized():
            self._resize_save_timer.start(350)

    def _flush_window_size(self):
        if not self.isMaximized():
            self._settings_store.setValue("window_size", self.size())

    def _apply_responsive_layout(self):
        w = self.width()
        should_compact = (w < 720) or self._sidebar_user_hidden
        if should_compact != self._sidebar_compact:
            self._set_sidebar_compact(should_compact)

        show_cmd = w >= 540
        if self.cmd_btn.isVisible() != show_cmd:
            self.cmd_btn.setVisible(show_cmd)
        if w < 640 and self.right_inspector.isVisible():
            self.right_inspector.setVisible(False)
            self.inspector_btn.setChecked(False)
        if hasattr(self, "chat_container"):
            self.chat_container.updateGeometry()
            self.chat_container.adjustSize()

    def _restore_window_state(self):
        saved_size = self._settings_store.value("window_size")
        if isinstance(saved_size, QSize) and saved_size.width() >= 360 and saved_size.height() >= 420:
            self.resize(saved_size)
        else:
            self.resize(1060, 720)
        last_ws = self._settings_store.value("last_workspace", "home")
        if last_ws not in self._page_keys:
            last_ws = "home"
        self.navigate_to(last_ws)

    def open_command_palette(self):
        actions = [
            ("nav:home", "Go to Home / Dashboard", "Workspace"),
            ("nav:chat", "Go to Chat", "Workspace"),
            ("nav:evolution", "Go to Evolution Profile", "Workspace"),
            ("nav:agents", "Go to AI Agents", "Workspace"),
            ("nav:workflows", "Go to Workflows", "Workspace"),
            ("nav:knowledge", "Go to Knowledge Base", "Workspace"),
            ("nav:research", "Go to Research", "Workspace"),
            ("nav:tools", "Go to Tools", "Workspace"),
            ("nav:runs", "Go to Runs & Execution", "Workspace"),
            ("nav:settings", "Go to Settings", "Workspace"),
            ("act:new_chat", "New Conversation", "Ctrl+N"),
            ("act:new_project", "Link Project Folder", "Ctrl+Shift+N"),
            ("act:downloads", "Open Media Downloader", "Tools"),
            ("act:image_gen", "Open Image Generation", "Tools"),
            ("act:video_gen", "Open Video Generation", "Tools"),
            ("act:inspector", "Toggle Context Inspector", "View"),
        ]
        dlg = CommandPalette(actions, self)
        dlg.action_triggered.connect(self._run_palette_action)
        dlg.exec()

    def _run_palette_action(self, action_id: str):
        if action_id.startswith("nav:"):
            self.navigate_to(action_id.split(":", 1)[1])
        elif action_id == "act:new_chat":
            self.start_new_chat()
        elif action_id == "act:new_project":
            self.link_project_folder()
        elif action_id in ("act:downloads", "act:image_gen", "act:video_gen"):
            self.navigate_to("tools")
            self.tools_ws.open_tool(action_id.split(":", 1)[1])
        elif action_id == "act:inspector":
            self._toggle_inspector()

    def _set_status(self, text: str):
        self.status.setText(text)

    # ------------------------
    # Helpers: Welcome, Model & Tray
    # ------------------------
    def _profile_name(self) -> str:
        profile = self.controller.manager.memory_store.get_profile()
        return (profile.get("nickname") or profile.get("name") or "").strip()

    def _welcome_text(self) -> str:
        who = self._profile_name()
        if who:
            return f"Welcome back, {who.split()[0]}. Where should we pick up?"
        return "Welcome back. Where should we pick up?"

    def _refresh_profile_ui(self):
        self.home_ws.update_greeting(self._profile_name())
        self.welcome_label.setText(self._welcome_text())
        self._set_status("Profile saved")

    def _active_model_label(self) -> str:
        override = self.controller.manager.llm.get_active_model()
        if override:
            _, mod = override
            for opt in self.controller.manager.llm.get_available_models():
                if opt["provider"] == override[0] and opt["model"] == mod:
                    return f"✦ {opt['label']} ▾"
            return f"✦ {mod} ▾"
        return "✦ Auto (Split-Brain) ▾"

    def _show_model_menu(self, anchor_btn=None):
        anchor = anchor_btn or self.model_selector_btn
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
        menu.exec(anchor.mapToGlobal(anchor.rect().topLeft()))

    def _select_model(self, provider: str, model: str):
        self.controller.manager.set_session_model(provider, model)
        lbl = self._active_model_label()
        self.model_selector_btn.setText(lbl)
        self.chat_model_top_btn.setText(lbl)
        self.home_ws.model_btn.setText(lbl)
        self.inspector_model_lbl.setText(f"Model: {model or 'Auto (Split-Brain)'}")
        self._set_status(f"Model: {model or 'Auto (Split-Brain)'}")

    def _init_tray(self):
        if getattr(self, "tray", None) is not None:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(create_luna_icon(64))
        self.tray.setToolTip("Luna Assistant (Alt+Space)")

        menu = QMenu(self)
        open_act = QAction("Open Luna", self)
        open_act.triggered.connect(self.restore_from_tray)
        new_chat_act = QAction("Start New Chat", self)
        new_chat_act.triggered.connect(self._tray_start_new_chat)
        voice_chat_act = QAction("Start Voice Chat", self)
        voice_chat_act.triggered.connect(self._tray_start_voice_chat)
        self.tray_wake_action = QAction("Disable Wake Word Detection", self)
        self.tray_wake_action.triggered.connect(self._tray_toggle_wake_word)
        settings_act = QAction("Settings", self)
        settings_act.triggered.connect(self._tray_open_settings)
        quit_act = QAction("Exit Luna", self)
        quit_act.triggered.connect(self.exit_application)

        menu.addAction(open_act)
        menu.addAction(new_chat_act)
        menu.addAction(voice_chat_act)
        menu.addAction(self.tray_wake_action)
        menu.addAction(settings_act)
        menu.addSeparator()
        menu.addAction(quit_act)
        menu.aboutToShow.connect(self._update_tray_state)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self._update_tray_state()
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def _update_tray_state(self):
        wake_active = False
        if hasattr(self, "wake_worker"):
            wake_active = bool(
                getattr(self, "_wake_cfg", None)
                and self._wake_cfg.enabled
                and not getattr(self.wake_worker, "_paused", False)
            )
        if hasattr(self, "tray_wake_action"):
            self.tray_wake_action.setText(
                "Disable Wake Word Detection" if wake_active else "Enable Wake Word Detection"
            )
        if getattr(self, "tray", None) is not None:
            if self._active_voice_conversation:
                state_txt = "Voice Active"
            elif wake_active:
                state_txt = "Wake Word Listening"
            elif self._in_tray_mode():
                state_txt = "Running in Background"
            else:
                state_txt = "Ready"
            self.tray.setToolTip(f"Luna Assistant • {state_txt} (Alt+Space)")

    def _tray_start_new_chat(self):
        self.restore_from_tray()
        self._start_new_chat_from_home()

    def _tray_start_voice_chat(self):
        self.restore_from_tray()
        self.on_speak_from_home()

    def _tray_toggle_wake_word(self):
        if not hasattr(self, "wake_worker"):
            return
        paused = getattr(self.wake_worker, "_paused", False)
        if paused:
            if getattr(self, "_wake_cfg", None) is not None:
                self._wake_cfg.enabled = True
            self.wake_worker.resume()
            self._set_status("Wake Word Listening")
        else:
            self.wake_worker.pause()
            self._set_status("Wake Word Paused")
        self._update_tray_state()

    def _tray_open_settings(self):
        self.restore_from_tray()
        self.open_settings()

    def restore_from_tray(self):
        self._active_voice_conversation = False
        self.pill.hide()
        if hasattr(self, "wake_worker"):
            self.wake_worker.pause()
        self.showNormal()
        self.activateWindow()
        self.raise_()
        if hasattr(self, "input"):
            self.input.setFocus()
        self._set_status("Idle")
        self._update_tray_state()

    def start_minimized(self):
        """Initialize in background without displaying the main window."""
        if not QSystemTrayIcon.isSystemTrayAvailable() or getattr(self, "tray", None) is None:
            self.showMinimized()
            return
        self.hide()
        if hasattr(self, "wake_worker") and getattr(self, "_wake_cfg", None) and self._wake_cfg.enabled:
            self.wake_worker.resume()
        self._update_tray_state()

    def _in_tray_mode(self) -> bool:
        return not self.isVisible() or self.isMinimized()

    def toggle_visibility(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
            if not self._active_voice_conversation and getattr(self, "_wake_cfg", None) and self._wake_cfg.enabled:
                self.wake_worker.resume()
            self._update_tray_state()
        else:
            self.restore_from_tray()

    def exit_application(self):
        """Perform an explicit full shutdown of Luna and its background services."""
        if self._exiting:
            return
        self._exiting = True
        try:
            self._flush_window_size()
        except Exception:
            pass
        for timer_name in ("_scheduler_timer", "_companion_timer", "_resize_save_timer", "_responsive_timer"):
            t = getattr(self, timer_name, None)
            if t is not None:
                try:
                    t.stop()
                except Exception:
                    pass
        if hasattr(self, "reminder_worker"):
            try:
                self.reminder_worker.stop()
            except Exception:
                pass
        if hasattr(self, "wake_worker"):
            try:
                self.wake_worker.stop()
            except Exception:
                pass
        if hasattr(self, "controller") and getattr(self.controller, "tts", None) is not None:
            try:
                self.controller.tts.stop()
            except Exception:
                pass
        if getattr(self, "tray", None) is not None:
            try:
                self.tray.hide()
            except Exception:
                pass
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        if self._exiting:
            event.accept()
            return
        tray_available = QSystemTrayIcon.isSystemTrayAvailable() and getattr(self, "tray", None) is not None
        if not self.settings_ws.tray_chk.isChecked() or not tray_available:
            event.accept()
            self.exit_application()
            return
        event.ignore()
        self.hide()
        if not self._active_voice_conversation and getattr(self, "_wake_cfg", None) and self._wake_cfg.enabled:
            self.wake_worker.resume()
        self._update_tray_state()
        if self.settings_ws.notif_chk.isChecked() and self.tray is not None:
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
            name = os.path.basename(ws) or ws
            self.project_pill_btn.setText(f"📁 {name} ▾")
            self.project_pill_btn.setToolTip(ws)
            self.inspector_proj_lbl.setText(f"Project: {name}\n{ws}")
        else:
            self.project_pill_btn.setText("📁 No Project ▾")
            self.project_pill_btn.setToolTip("Click to select or link a project directory")
            self.inspector_proj_lbl.setText("Project: General (None)")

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
        self.knowledge_ws.refresh()
        if hasattr(self, "agent_tab"):
            self.agent_tab.set_active_workspace(path)
        self._set_status(f"Project: {os.path.basename(path)}" if path else "Idle")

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
            self.knowledge_ws.refresh()

    def refresh_history_sidebar(self):
        self.project_tree.clear()
        sessions = self.controller.list_sessions()
        search_q = (
            self.sidebar_search_input.text().strip().lower()
            if hasattr(self, "sidebar_search_input")
            else ""
        )
        if search_q:
            sessions = [s for s in sessions if search_q in (s.get("title") or "").lower()]
        linked_dirs = self.controller.manager.memory_store.get_linked_directories()
        active_ws = self.controller.manager.active_workspace
        cur_sid = self.controller.manager.current_session_id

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
        title_lbl.setStyleSheet("background: transparent; color: #F4F3FA; font-size: 9pt;")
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
        exp_md = menu.addAction("Export as Markdown...")
        exp_md.triggered.connect(lambda: self._export_session(sid, session.get("title", "chat"), "md"))
        exp_json = menu.addAction("Export as JSON...")
        exp_json.triggered.connect(lambda: self._export_session(sid, session.get("title", "chat"), "json"))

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
        self.navigate_to("chat")
        data = item.data(0, Qt.ItemDataRole.UserRole) or {}
        kind = data.get("type")
        if kind == "project":
            ws = data.get("path", "")
            self.controller.manager.set_active_workspace(ws)
            self._update_project_pill()
            self._set_status(f"Project: {os.path.basename(ws)}" if ws else "Idle")
        elif kind == "session":
            sid = data.get("id")
            if not sid:
                return
            msgs = self.controller.load_session(sid)
            self._update_project_pill()
            lbl = self._active_model_label()
            self.model_selector_btn.setText(lbl)
            self.chat_model_top_btn.setText(lbl)
            self.home_ws.model_btn.setText(lbl)
            self._clear_chat_bubbles()
            self._media_cards.clear()
            session_jobs = list(reversed(self.media_controller.job_store.list_jobs(limit=50, session_id=sid)))

            def _to_epoch(ts_str: str) -> float:
                if not ts_str:
                    return 0.0
                try:
                    from datetime import datetime
                    s = ts_str.strip()
                    if s.endswith("Z"):
                        s = s[:-1] + "+00:00"
                    return datetime.fromisoformat(s).timestamp()
                except Exception:
                    return 0.0

            timeline = []
            last_msg_ts = 0.0
            for idx, msg in enumerate(msgs):
                ts = _to_epoch(msg.get("created_at", ""))
                if ts <= 0.0:
                    ts = last_msg_ts + 0.001
                last_msg_ts = ts
                timeline.append((ts, 0, idx, "msg", msg))
            for idx, job in enumerate(session_jobs):
                jts = _to_epoch(getattr(job, "created_at", ""))
                if jts <= 0.0:
                    jts = last_msg_ts + 0.001
                # Place job card right after its corresponding assistant ack message
                timeline.append((jts + 0.5, 1, idx, "job", job))
            timeline.sort(key=lambda x: (x[0], x[1], x[2]))

            for _ts, _kind_ord, _idx, kind_item, payload in timeline:
                if kind_item == "msg":
                    self.add_message(
                        payload["content"],
                        payload["role"] == "user",
                        model_meta=payload.get("metadata"),
                    )
                else:
                    self._insert_media_card(payload)

            self.center_stack.setCurrentIndex(1 if (msgs or session_jobs) else 0)
            self.refresh_history_sidebar()
            self._set_status("Idle")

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
        reply = QMessageBox.question(
            self,
            "Delete Conversation",
            "Delete this conversation from history? Generated media files on disk will be kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        was_current = (sid == self.controller.manager.current_session_id)
        self.controller.delete_session(sid)
        if was_current:
            self._clear_chat_bubbles()
            self._media_cards.clear()
            self.center_stack.setCurrentIndex(0)
        self.refresh_history_sidebar()

    def _clear_chat_bubbles(self):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    # ------------------------
    # Cross-Workspace Launchers
    # ------------------------
    def _start_new_chat_from_home(self):
        self.start_new_chat()
        self.navigate_to("chat")
        self.input.setFocus()

    def _send_from_home(self, text: str):
        if self.controller.manager.history or self.chat_layout.count() > 1:
            self.start_new_chat()
        self.navigate_to("chat")
        self.input.setPlainText(text)
        self.handle_text()

    def _prefill_chat(self, text: str):
        self.navigate_to("chat")
        self.input.setPlainText(text)
        self.input.setFocus()

    def _handle_quick_action(self, action: str):
        if action == "attach_and_summarize":
            self.navigate_to("chat")
            self.attach_file()
        elif action == "open_research":
            self.navigate_to("research")
        elif action == "open_workflows":
            self.navigate_to("workflows")
        else:
            self._send_from_home(action)

    def _run_prompt_in_runs(self, title: str, goal: str):
        if self._is_processing:
            QMessageBox.information(self, "Run in Progress", "Please wait or cancel the current active run.")
            return
        self.navigate_to("runs")
        self.runs_ws.start_run(title)
        self._cancelled = False
        self._set_processing(True)
        self._set_status(f"Running: {title}")

        self.worker = Worker(self.controller, goal)
        self.worker.step_updated.connect(self._on_run_step)
        self.worker.approval_requested.connect(
            lambda t, a, tier, desc, w=self.worker: self._on_approval_requested(w, t, a, tier, desc)
        )
        self.worker.finished.connect(self._on_run_finished)
        self.worker.start()

    def _on_run_step(self, msg: str):
        if self._cancelled:
            return
        self.runs_ws.set_stage(2)
        self.runs_ws.append_log(msg)
        self._set_status(msg)

    def _on_run_finished(self, response):
        self._set_processing(False)
        text = "\n".join(response) if isinstance(response, list) else str(response)
        self.runs_ws.finish_run(text, success=not self._cancelled)
        self.refresh_history_sidebar()
        self._set_status("Idle" if not self._cancelled else "Stopped")

    def _send_image_to_video(self, image_path: str):
        style_id = self.image_gen_tab.style_combo.currentData() or ""
        self.video_gen_tab.set_start_image(image_path, style_id=style_id)
        self.navigate_to("tools")
        self.tools_ws.open_tool("video_gen")

    def start_new_chat(self):
        self.navigate_to("chat")
        self.controller.new_chat()
        self._clear_chat_bubbles()
        self._media_cards.clear()
        self.welcome_label.setText(self._welcome_text())
        self.center_stack.setCurrentIndex(0)
        self._update_project_pill()
        lbl = self._active_model_label()
        self.model_selector_btn.setText(lbl)
        self.chat_model_top_btn.setText(lbl)
        self.home_ws.model_btn.setText(lbl)
        self.refresh_history_sidebar()
        self._set_status("New Conversation")

    # ------------------------
    # Settings & Notifications
    # ------------------------
    def open_settings(self, initial_tab: int = 0):
        section_map = {
            0: "Voice & Audio",
            1: "User Profile",
            2: "Integrations & Accounts",
            3: "Integrations & Accounts",
        }
        self.navigate_to("settings")
        if hasattr(self.settings_ws, "select_section"):
            self.settings_ws.select_section(section_map.get(initial_tab, "General"))

    def _on_unified_settings_applied(self, vals: dict):
        self.controller.apply_settings(
            vals["voice_choice"],
            vals["device"],
            vals["conversation_model"],
            stt_language=vals.get("stt_language"),
            wake_word_config=vals.get("wake_word_config"),
        )
        if vals.get("wake_word_config") is not None:
            self._wake_cfg = vals["wake_word_config"]
            self.wake_worker.reload_config(self._wake_cfg)
            if self._wake_cfg.enabled and not self._active_voice_conversation:
                self.wake_worker.resume()
            elif not self._wake_cfg.enabled:
                self.wake_worker.pause()
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_voice_profile_name(
                self.controller.get_voice_settings()[0].replace("profile:", "")
            )
        self._refresh_profile_ui()
        lbl = self._active_model_label()
        self.model_selector_btn.setText(lbl)
        self.chat_model_top_btn.setText(lbl)
        self.home_ws.model_btn.setText(lbl)
        self.download_tab.sync_settings_from_store()
        self._set_status("Settings saved")

    def _register_macro_shortcuts(self):
        from ui.components.macros import load_macros
        for sc in getattr(self, "_macro_shortcuts", []):
            sc.setEnabled(False)
            sc.deleteLater()
        self._macro_shortcuts = []
        for m in load_macros():
            if m.enabled and m.shortcut:
                sc = QShortcut(QKeySequence(m.shortcut), self)
                sc.activated.connect(lambda aid=m.action_id: self._execute_macro_action(aid))
                self._macro_shortcuts.append(sc)

    def _show_macros_menu(self):
        from ui.components.macros import load_macros
        menu = QMenu(self)
        enabled = [m for m in load_macros() if m.enabled]
        if not enabled:
            act = menu.addAction("No enabled macros — configure in Settings")
            act.triggered.connect(lambda: self.open_settings() or self.settings_ws.select_section("Shortcuts & Macros"))
        else:
            for m in enabled:
                txt = f"{m.label}  ({m.shortcut})" if m.shortcut else m.label
                act = menu.addAction(txt)
                act.triggered.connect(lambda _, aid=m.action_id: self._execute_macro_action(aid))
            menu.addSeparator()
            cfg = menu.addAction("Configure Macros...")
            cfg.triggered.connect(lambda: (self.navigate_to("settings"), self.settings_ws.select_section("Shortcuts & Macros")))
        menu.exec(self.macros_btn.mapToGlobal(self.macros_btn.rect().bottomLeft()))

    def _execute_macro_action(self, action_id: str):
        if action_id == "start_voice_chat":
            self._enter_voice_mode()
        elif action_id == "return_to_text_chat":
            if self.is_voice_mode_active():
                self._exit_voice_mode()
            else:
                self.navigate_to("chat")
        elif action_id == "toggle_voice_playback":
            if hasattr(self, "voice_stage_ws"):
                self.voice_stage_ws.mute_btn.click()
        elif action_id == "toggle_listening":
            if self._active_voice_conversation:
                self._exit_voice_mode()
            else:
                self._enter_voice_mode()
        elif action_id == "switch_conversation_mode":
            self._toggle_voice_mode()
        elif action_id == "switch_model":
            self._show_model_menu(self.model_selector_btn)
        elif action_id == "start_temporary_chat":
            self._toggle_incognito_mode(not self.controller.manager.incognito)
        elif action_id == "start_new_chat":
            self._start_new_chat_from_home()
        elif action_id == "open_settings":
            self.open_settings()
        elif action_id == "toggle_captions":
            if hasattr(self, "voice_stage_ws"):
                self.voice_stage_ws.cc_btn.click()
        elif action_id == "toggle_wake_word":
            if hasattr(self, "wake_worker"):
                if getattr(self.wake_worker, "_paused", False):
                    self.wake_worker.resume()
                    self._set_status("Wake Word On")
                else:
                    self.wake_worker.pause()
                    self._set_status("Wake Word Paused")

    def _on_timer_finished(self, msg: str):
        self.add_message(msg, False)
        self.tray.showMessage("Luna Timer", msg, QSystemTrayIcon.MessageIcon.Information, 4000)

    def _start_deep_research(self, query: str, mode: str):
        from ui.worker import ResearchWorker

        self.navigate_to("runs")
        self.runs_ws.start_run(f"Research ({mode}): {query[:50]}")
        self._research_worker = ResearchWorker(
            self.controller.manager.llm,
            self.controller.manager.memory_store,
            query,
            mode,
        )
        self._research_worker.step_updated.connect(self.runs_ws.append_log)
        self._research_worker.finished.connect(self._on_research_finished)
        self._research_worker.start()

    def _on_research_finished(self, report):
        md = getattr(report, "markdown", "") or ""
        self.runs_ws.finish_run(md, success=bool(md and not md.startswith("Research failed:")))
        self.navigate_to("chat")
        self.add_message(f"[{report.mode}] {report.query}", True)
        self.add_message(md, False)
        if not self.controller.manager.incognito and self.controller.manager.current_session_id:
            self.controller.manager.memory_store.add_message(
                "user", f"[{report.mode}] {report.query}", session_id=self.controller.manager.current_session_id
            )
            self.controller.manager.memory_store.add_message(
                "assistant", md, session_id=self.controller.manager.current_session_id
            )

    def _on_scheduler_tick(self):
        try:
            due = self._scheduler_service.tick()
        except Exception:
            return
        for rem in due.get("due_reminders", []):
            text = rem.get("message", "Reminder")
            if hasattr(self, "tray") and self.tray.isVisible():
                self.tray.showMessage("Luna Reminder", text, QSystemTrayIcon.MessageIcon.Information, 6000)
            self.add_message(f"⏰ **Reminder:** {text}", False)
        for wf in due.get("due_workflows", []):
            if not self._is_processing:
                self.controller.manager.memory_store.record_workflow_run(
                    wf["id"], wf["name"], status="scheduled"
                )
                self._run_prompt_in_runs(
                    wf["name"],
                    f"Execute scheduled workflow '{wf['name']}' with steps: {wf['steps']}",
                )

    def _on_proactive_reminder(self, msg: str):
        self.add_message(msg, False)
        self.tray.showMessage("Luna Reminder", msg, QSystemTrayIcon.MessageIcon.Information, 5000)
        if self._in_tray_mode():
            self.pill.show_pill(msg, "#4ADE80")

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

    def on_wake_detected(self, event=None):
        if self._active_voice_conversation:
            return
        if self.controller.manager.history or self.chat_layout.count() > 1:
            self.start_new_chat()
        self._active_voice_conversation = True
        self._silence_streak = 0
        alias = getattr(event, "alias", "Luna") if event is not None else "Luna"
        initial_audio = getattr(event, "audio_buffer", None) if event is not None else None
        if self._in_tray_mode():
            self.pill.show_pill(f"Awake ({alias}) — Listening...", "#A78BFA")
        self._play_wake_chime()
        self.handle_voice(initial_audio=initial_audio)

    def on_speak_from_home(self):
        if self._active_voice_conversation or self.is_voice_mode_active():
            return
        if self.controller.manager.history or self.chat_layout.count() > 1:
            self.start_new_chat()
        self._enter_voice_mode()

    def on_mic_clicked(self):
        if self._active_voice_conversation or self.is_voice_mode_active():
            return
        self._enter_voice_mode()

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

    def _update_chat_breadcrumb(self):
        if self._page_keys[self.main_stack.currentIndex()] != "chat":
            return
        if self.controller.manager.incognito:
            self.breadcrumb_lbl.setText("Temporary Chat")
            return
        sid = self.controller.manager.current_session_id
        title = "Chat"
        if sid:
            for s in self.controller.list_sessions():
                if s.get("id") == sid and s.get("title") and s.get("title") != "New Chat":
                    t = s["title"].strip()
                    title = (t[:46] + "...") if len(t) > 48 else t
                    break
        self.breadcrumb_lbl.setText(title)

    def _toggle_incognito_mode(self, checked: bool):
        self.controller.manager.set_incognito(checked)
        for btn in (self.incognito_btn, self.home_ws.incognito_btn):
            if btn.isChecked() != checked:
                btn.blockSignals(True)
                btn.setChecked(checked)
                btn.blockSignals(False)
        self.home_ws.set_incognito_active(checked)
        self.start_new_chat()
        if checked:
            self.welcome_sub.setText("Temporary Chat active — messages won't be saved to history or memory.")
            self._set_status("Temporary Chat")
        else:
            self.welcome_sub.setText("Link a project folder or ask Luna to run a task.")
            self._set_status("Idle")
        self._update_chat_breadcrumb()

    def _export_session(self, sid: str, title: str, fmt: str):
        safe = "".join(c if c.isalnum() or c in ("-", "_", " ") else "_" for c in (title or "chat")).strip() or "chat"
        ext = "json" if fmt == "json" else "md"
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Conversation",
            f"{safe}.{ext}",
            f"{ext.upper()} Files (*.{ext});;All Files (*.*)",
        )
        if not out_path:
            return
        content = self.controller.manager.memory_store.export_session(sid, fmt=fmt)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content)

    def _attach_file_path(self, path: str):
        if path and os.path.exists(path):
            self._attached_file = path
            name = os.path.basename(path)
            ext = os.path.splitext(path)[1].lower()
            size_kb = max(1, os.path.getsize(path) // 1024)
            is_img = ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
            if is_img:
                pm = QPixmap(path)
                if not pm.isNull():
                    self.attach_thumb.setPixmap(
                        pm.scaled(
                            36,
                            36,
                            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                    self.attach_thumb.setText("")
                else:
                    self.attach_thumb.setPixmap(QPixmap())
                    self.attach_thumb.setText("IMG")
            else:
                self.attach_thumb.setPixmap(QPixmap())
                self.attach_thumb.setText((ext.lstrip(".") or "FILE").upper()[:4])

            self.attach_label.setText(f"{name} · {size_kb} KB")
            self.attach_preview.show()
            self.home_ws.attach_chip.setText(f"Attached: {name}")
            self.inspector_attach_lbl.setText(f"Attachment: {name}")

    def _clear_attachment(self):
        self._attached_file = None
        self.attach_thumb.setPixmap(QPixmap())
        self.attach_thumb.setText("")
        self.attach_label.setText("")
        self.attach_preview.hide()
        self.home_ws.attach_chip.setText("")
        self.inspector_attach_lbl.setText("Attachments: None")

    def attach_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Attach File for Luna",
            self.controller.manager.active_workspace or "",
            "All Supported (*.*);;Documents (*.txt *.md *.pdf *.docx *.xlsx *.pptx *.csv *.json);;Images (*.png *.jpg *.jpeg *.webp);;Code (*.py *.js *.ts *.html)",
        )
        if path:
            self._attach_file_path(path)

    # ------------------------
    # TEXT INPUT & STOP (THREADING)
    # ------------------------
    def _set_processing(self, active: bool):
        self._is_processing = active
        if active:
            self.send_btn.setText("■")
            self.send_btn.setToolTip("Stop")
            self.send_btn.setStyleSheet("background-color: #FB7185; color: #080A12; border-radius: 8px;")
        else:
            self.send_btn.setText("→")
            self.send_btn.setToolTip("Send")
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
        if self._stream_bubble is not None:
            if not self._stream_bubble.label.text().strip():
                self._stream_bubble.setParent(None)
                self._stream_bubble.deleteLater()
            self._stream_bubble = None
        self.mic_btn.setEnabled(True)
        self._set_processing(False)
        self.pill.hide()
        self._set_status("Stopped")
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_orb_state(OrbState.IDLE, "Idle")

    def _on_step_updated(self, msg: str):
        if self._cancelled:
            return
        self.runs_ws.append_log(msg)
        if hasattr(self, "typing_bubble") and self.typing_bubble is not None:
            self.typing_bubble.label.setText(msg)
            self.chat_container.adjustSize()
            self.scroll_to_bottom()
            self._set_status("Working...")
        else:
            self._set_status(msg)
        if self._in_tray_mode() and self._active_voice_conversation:
            self.pill.show_pill(msg, "#A78BFA")

    def _on_approval_requested(self, worker_obj, tool_name: str, args: dict, tier: int, description: str):
        if self._cancelled:
            worker_obj.provide_approval(False)
            return
        self._set_status(f"Approval required: {tool_name}")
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

        display_text = text if text else f"Attached: {os.path.basename(attachment)}"

        self.add_message(display_text, True, attachment_path=attachment)
        self.input.clear()
        self._clear_attachment()

        is_img_attach = bool(
            attachment
            and os.path.splitext(attachment)[1].lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
        )

        if text and (attachment is None or is_img_attach):
            refs = (
                [{"path": attachment, "role": "style_subject", "label": os.path.basename(attachment)}]
                if is_img_attach
                else None
            )
            if self._chat_mode in ("image", "video"):
                forced_intent = "image_gen" if self._chat_mode == "image" else "video_gen"
                self._start_conversational_media_job(
                    IntentResult(intent=forced_intent, prompt=text, references=refs)
                )
                return
            intent_res = classify_media_intent(
                text,
                active_project_id=self._active_media_project_id,
                last_image_path=self._last_generated_image_path,
                has_image_attachment=is_img_attach,
                last_image_style=self._last_image_style,
                last_image_instruction=self._last_image_instruction,
            )
            if intent_res.intent == "clarify":
                self.add_message(intent_res.clarification, False)
                return
            if intent_res.intent in ("image_gen", "image_edit", "video_gen", "video_refine"):
                if intent_res.intent == "image_gen":
                    resolved_prompt, resolved_style = self._resolve_contextual_image_prompt(
                        intent_res.prompt or text
                    )
                    if resolved_prompt is None:
                        self.add_message(
                            "What should the image show? Please describe the subject and style you want me to generate.",
                            False,
                        )
                        return
                    intent_res.prompt = resolved_prompt
                    if resolved_style and not intent_res.style_preset:
                        intent_res.style_preset = resolved_style
                if refs and not intent_res.references:
                    intent_res.references = refs
                self._start_conversational_media_job(intent_res)
                return

        self._cancelled = False
        self._set_processing(True)
        self._set_status("Thinking...")
        self.runs_ws.start_run(display_text[:60])
        self.show_typing()
        self.refresh_history_sidebar()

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
    def handle_voice(self, initial_audio=None):
        self.wake_worker.pause()
        self._cancelled = False
        self._set_processing(True)
        self.mic_btn.setEnabled(False)
        self._set_status("Listening...")
        self._stream_bubble = None
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_orb_state(OrbState.LISTENING, "Listening")
            self.voice_stage_ws.set_luna_caption("Listening...")
        if self._active_voice_conversation and self._in_tray_mode():
            self.pill.show_pill("Listening...", "#A78BFA")

        attachment = self._attached_file
        self._attached_file = None
        self.attach_label.setText("")

        self.voice_worker = VoiceWorker(
            self.controller,
            attachment_path=attachment,
            initial_audio=initial_audio,
        )
        self.voice_worker.user_text_ready.connect(self._on_voice_user_text)
        self.voice_worker.partial_received.connect(self._on_voice_partial)
        self.voice_worker.barge_in_detected.connect(self._on_voice_barge_in)
        self.voice_worker.state_changed.connect(self._set_status)
        self.voice_worker.chunk_received.connect(self._on_voice_chunk)
        self.voice_worker.playback_caption_updated.connect(self._on_playback_caption)
        self.voice_worker.step_updated.connect(self._on_step_updated)
        self.voice_worker.approval_requested.connect(
            lambda t, a, tier, desc, w=self.voice_worker: self._on_approval_requested(w, t, a, tier, desc)
        )
        self.voice_worker.speaking_started.connect(self._on_voice_speaking_started)
        self.voice_worker.finished.connect(self.on_voice_response)
        self.voice_worker.start()

    def is_voice_mode_active(self) -> bool:
        return hasattr(self, "chat_mode_stack") and self.chat_mode_stack.currentIndex() == 1

    def _load_voice_cc_preference(self) -> bool:
        val = self._settings_store.value("voice/closed_captions_enabled", True)
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() not in ("false", "0", "no", "off")

    def _on_voice_cc_toggled(self, enabled: bool):
        self._settings_store.setValue("voice/closed_captions_enabled", bool(enabled))

    def _toggle_voice_mode(self):
        if self.is_voice_mode_active() or self._active_voice_conversation:
            self._exit_voice_mode()
        else:
            self._enter_voice_mode()

    def _enter_voice_mode(self):
        self.navigate_to("chat")
        self.chat_mode_stack.setCurrentIndex(1)
        self.voice_stage_ws.set_cc_enabled(self._load_voice_cc_preference())
        self.voice_stage_ws.set_stage_active(True)
        self.voice_mode_btn.setText("✕")
        self.voice_mode_btn.setToolTip("Exit Voice Mode")
        self.voice_mode_btn.setStyleSheet(
            "QPushButton { background-color: #FB7185; color: #080A12; border-radius: 15px; font-weight: 700; }"
            "QPushButton:hover { background-color: #FDA4AF; }"
        )
        self._active_voice_conversation = True
        self._silence_streak = 0

        if self.controller.is_voice_ready():
            self.voice_stage_ws.set_orb_state(OrbState.LISTENING, "Listening")
            self.handle_voice()
        else:
            self.voice_stage_ws.set_orb_state(OrbState.TRANSCRIBING, "Loading voice...")
            self.voice_stage_ws.set_user_caption("")
            self.voice_stage_ws.set_luna_caption("Loading voice engine...")
            self._set_status("Loading voice engine...")
            self._voice_warmup_worker = VoiceWarmupWorker(self.controller)
            self._voice_warmup_worker.finished.connect(self._on_voice_warmup_finished)
            self._voice_warmup_worker.start()

    def _on_voice_warmup_finished(self, err: str = ""):
        if not self._active_voice_conversation or not self.is_voice_mode_active():
            return
        if err:
            self._active_voice_conversation = False
            self.voice_stage_ws.set_orb_state(OrbState.ERROR, "Error")
            self.voice_stage_ws.set_luna_caption(f"Voice engine error: {err}")
            self._set_status("Voice Error")
            return
        self.voice_stage_ws.set_orb_state(OrbState.LISTENING, "Listening")
        self.voice_stage_ws.set_luna_caption("Listening...")
        self.handle_voice()

    def _exit_voice_mode(self):
        if self._is_processing or self._active_voice_conversation:
            self.cancel_processing()
        self._active_voice_conversation = False
        self.voice_stage_ws.set_stage_active(False)
        self.voice_stage_ws.set_orb_state(OrbState.IDLE, "Idle")
        has_msgs = self.chat_layout.count() > 1
        self.center_stack.setCurrentIndex(1 if has_msgs else 0)
        self.chat_mode_stack.setCurrentIndex(0)
        self.voice_mode_btn.setText("✦")
        self.voice_mode_btn.setToolTip("Start Voice")
        self.voice_mode_btn.setStyleSheet(
            "QPushButton { background-color: #A78BFA; color: #080A12; border-radius: 15px; font-weight: 700; }"
            "QPushButton:hover { background-color: #C4B5FD; }"
        )
        self.input.setPlaceholderText("Ask Luna anything, or type a command...")

    def _on_voice_stage_talk(self):
        if self._active_voice_conversation:
            return
        self._enter_voice_mode()

    def _on_voice_mute_toggled(self, enabled: bool):
        self.controller.voice_output_enabled = bool(enabled) if hasattr(self.controller, "voice_output_enabled") else True
        if not enabled:
            self.controller.stop_speaking()

    def _on_voice_partial(self, partial: str):
        if self._cancelled:
            return
        snippet = (partial or "").strip()
        if snippet:
            self._set_status(f"Transcribing: {snippet[:48]}")
            if hasattr(self, "voice_stage_ws"):
                self.voice_stage_ws.set_orb_state(OrbState.TRANSCRIBING, "Transcribing")
                self.voice_stage_ws.set_user_caption(snippet)

    def _on_voice_barge_in(self):
        self._set_status("Interrupted")
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_orb_state(OrbState.INTERRUPTED, "Interrupted")
        if self._active_voice_conversation and self._in_tray_mode():
            self.pill.show_pill("Interrupted — Listening...", "#F59E0B")

    def _on_voice_speaking_started(self):
        self._set_status("Speaking")
        self.wake_worker.notify_response_playback()
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_orb_state(OrbState.SPEAKING, "Speaking")
            self.voice_stage_ws.set_luna_caption("")
        if self._active_voice_conversation and self._in_tray_mode():
            self.pill.show_pill("Speaking...", "#4ADE80")

    def _check_companion_proactivity(self):
        if self._is_processing or self._active_voice_conversation or self.input.text().strip():
            return
        import threading

        def _bg():
            msg = self.controller.manager.proactivity_manager.generate_proactive_message(
                self.controller.manager,
                is_busy=self._is_processing,
            )
            if msg:
                self.timer_finished_signal.emit(msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _on_voice_user_text(self, text: str):
        if self._cancelled:
            return
        self.add_message(text, True)
        self._set_status("Thinking & Speaking...")
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_orb_state(OrbState.THINKING, "Thinking")
            self.voice_stage_ws.set_user_caption(text)
            self.voice_stage_ws.set_luna_caption("")
        self._stream_bubble = ChatBubble("", False)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self._stream_bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def _on_playback_caption(self, spoken_text: str):
        if self._cancelled:
            return
        if hasattr(self, "voice_stage_ws"):
            self.voice_stage_ws.set_luna_caption(spoken_text)

    def _on_voice_chunk(self, delta: str):
        if self._cancelled or self._stream_bubble is None:
            return
        self._stream_bubble.label.setText(self._stream_bubble.label.text() + delta)
        self.chat_container.adjustSize()
        self.scroll_to_bottom()

    @staticmethod
    def _is_voice_end_phrase(text: str) -> bool:
        t = (text or "").strip()
        if not t:
            return False
        return bool(
            re.search(
                r"\b(goodbye|good\s+bye|bye(?:\s+now)?|see\s+(?:you|ya)(?:\s+later)?|"
                r"go\s+to\s+sleep|stop\s+listening|stop\s+talking|that'?s\s+all|"
                r"i'?m\s+done|we'?re\s+done|end\s+(?:conversation|voice)|exit\s+voice|close\s+voice)\b",
                t,
                re.IGNORECASE,
            )
            or re.search(
                r"(?:^|\b(?:okay|ok|alright|please|you\s+can)\s*,?\s*)(?:you\s+can\s+)?stop(?:\s+now)?[.!?]*$",
                t,
                re.IGNORECASE,
            )
            or re.match(r"^\s*(?:never\s*mind|cancel|be\s+quiet|quiet|shut\s+up)\s*[.!?]*$", t, re.IGNORECASE)
        )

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
                        self.pill.show_pill("Listening...", "#A78BFA")
                    self.handle_voice()
                    return
                self._end_voice_conversation()
            else:
                self._set_processing(False)
                self._set_status("Idle")
            return

        self._silence_streak = 0
        if self._stream_bubble is not None:
            if not self._stream_bubble.label.text().strip() and response:
                self._stream_bubble.label.setText(str(response))
            self._stream_bubble.set_model_attribution(
                getattr(self.controller.manager, "last_attribution", None)
            )
            self._stream_bubble = None
            self._set_processing(False)
            self._set_status("Idle")
            if hasattr(self, "voice_stage_ws"):
                if not response:
                    self.voice_stage_ws.set_luna_caption("No response received — check your LLM backend.")
                    self.voice_stage_ws.set_orb_state(OrbState.ERROR, "Error")
                else:
                    if not self.controller.voice_output_enabled:
                        self.voice_stage_ws.set_luna_caption(str(response))
                    self.voice_stage_ws.set_orb_state(OrbState.IDLE, "Idle")
            self.refresh_history_sidebar()
        else:
            self.add_message(text, True)
            self.on_response(response)

        if self._is_voice_end_phrase(text):
            self._end_voice_conversation()
            return

        if self._active_voice_conversation:
            if self._in_tray_mode():
                self.pill.show_pill("Listening...", "#A78BFA")
            self.handle_voice()

    def _end_voice_conversation(self):
        self._active_voice_conversation = False
        self._silence_streak = 0
        self._set_processing(False)
        self.pill.hide()
        self.wake_worker.notify_voice_session_ended()
        if self._in_tray_mode() or getattr(self, "_wake_cfg", None) and self._wake_cfg.enabled:
            self.wake_worker.resume()
        self._set_status("Idle")
        if hasattr(self, "voice_stage_ws") and self.is_voice_mode_active():
            self._exit_voice_mode()

    # ------------------------
    # RESPONSE & MESSAGE HANDLERS
    # ------------------------
    def on_response(self, response):
        self.remove_typing()
        self._set_processing(False)
        if self._cancelled:
            return

        attr = getattr(self.controller.manager, "last_attribution", None)
        if isinstance(response, list):
            for idx, r in enumerate(response):
                self.typewriter_effect(r, model_meta=attr if idx == len(response) - 1 else None)
            self.runs_ws.finish_run("\n".join(str(x) for x in response), success=True)
        else:
            self.typewriter_effect(response, model_meta=attr)
            self.runs_ws.finish_run(str(response), success=True)

        self.refresh_history_sidebar()
        self._update_chat_breadcrumb()
        self._set_status("Idle")

    def typewriter_effect(self, text, model_meta: dict | None = None):
        self.center_stack.setCurrentIndex(1)
        bubble = ChatBubble("", False, model_meta=model_meta)
        bubble.in_app_preview_requested.connect(self.media_overlay.open_items)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)

        self.current_text = ""
        self.full_text = text
        self.current_index = 0

        self.timer = QTimer()
        self.timer.timeout.connect(lambda: self._update_typing(bubble))
        self.timer.start(15)

    def _is_near_bottom(self, threshold: int = 48) -> bool:
        sb = self.scroll.verticalScrollBar()
        return sb.value() >= max(0, sb.maximum() - threshold)

    def _update_typing(self, bubble):
        if self.current_index < len(self.full_text):
            keep_bottom = self._is_near_bottom()
            self.current_text += self.full_text[self.current_index]
            import re as _re
            clean_partial = _re.sub(r"!\[[^\]]*\]\([^)]*\)", "", self.current_text)
            bubble.label.setText(clean_partial)
            self.current_index += 1
            if keep_bottom:
                self.scroll_to_bottom()
        else:
            self.timer.stop()
            bubble.set_final_content(self.full_text)

    def add_message(self, text, is_user, attachment_path: str | None = None, model_meta: dict | None = None):
        self.center_stack.setCurrentIndex(1)
        bubble = ChatBubble(text, is_user, attachment_path=attachment_path, model_meta=model_meta)
        bubble.in_app_preview_requested.connect(self.media_overlay.open_items)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, bubble)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def scroll_to_bottom(self):
        QTimer.singleShot(0, self._do_scroll)

    def _do_scroll(self):
        scrollbar = self.scroll.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    # ------------------------
    # Conversational Media Generation & Job Center
    # ------------------------
    def _open_plus_menu(self, anchor_btn=None):
        anchor = anchor_btn or self.upload_btn
        show_composer_plus_menu(
            anchor,
            active_mode=self._chat_mode,
            thinking_enabled=self._thinking_enabled,
            on_attach=self.attach_file,
            on_select_mode=lambda m: self._set_chat_mode("chat" if self._chat_mode == m else m),
            on_toggle_thinking=lambda: self._set_thinking_enabled(not self._thinking_enabled),
            on_open_tab=self._open_studio_tab,
            on_open_project=self._show_project_menu,
        )

    def _set_chat_mode(self, mode: str):
        self._chat_mode = mode if mode in ("image", "video") else "chat"
        pill_map = {
            "image": ("🖼 Image  ✕", "Describe the image you want to create..."),
            "video": ("🎬 Video  ✕", "Describe the video you want to generate..."),
            "chat": ("", "Ask Luna anything..."),
        }
        label, placeholder = pill_map[self._chat_mode]
        for btn in (self.mode_pill_btn, self.home_ws.mode_pill_btn):
            if label:
                btn.setText(label)
                btn.show()
            else:
                btn.hide()
        self.input.setPlaceholderText(placeholder)
        self.home_ws.home_input.setPlaceholderText(placeholder)

    def _set_thinking_enabled(self, enabled: bool):
        self._thinking_enabled = bool(enabled)
        effort = "high" if self._thinking_enabled else "none"
        self.controller.manager.llm.set_reasoning_effort(effort)
        for btn in (self.think_btn, self.home_ws.think_btn):
            btn.blockSignals(True)
            btn.setChecked(self._thinking_enabled)
            btn.blockSignals(False)
        self._set_status("Thinking: High" if self._thinking_enabled else "Thinking: Off")

    def _open_studio_tab(self, tool_key: str):
        self.navigate_to("tools")
        self.tools_ws.open_tool(tool_key)

    def _start_conversational_media_job(self, intent_res):
        if intent_res.intent in ("image_gen", "image_edit"):
            self._last_image_style = intent_res.style_preset or self._last_image_style
            self._last_image_instruction = intent_res.prompt or self._last_image_instruction
        sid = self.controller.manager.current_session_id or ""
        if sid:
            self.controller.manager.memory_store.add_message("user", intent_res.prompt, session_id=sid)
        job = self.media_controller.create_chat_job(
            intent_res,
            session_id=sid,
            active_project_id=self._active_media_project_id,
        )
        ack_map = {
            "image_gen": "I'm generating that image in the background now. You can keep chatting while it renders.",
            "image_edit": "I'm creating that image variation in the background now.",
            "video_gen": "I'm organizing the scenes, narration, and video clips in the background. You can keep chatting while it produces.",
            "video_refine": "Got it — I'm updating the active video project in the background without starting over.",
        }
        ack_text = ack_map.get(intent_res.intent, "Starting media generation in the background.")
        if sid:
            self.controller.manager.memory_store.add_message("assistant", ack_text, session_id=sid)
        self.add_message(ack_text, False)
        self._insert_media_card(job)
        self.refresh_history_sidebar()
        self._launch_media_worker(job.job_id)

    def _insert_media_card(self, job):
        self.center_stack.setCurrentIndex(1)
        card = ChatMediaCard(job)
        card.cancel_requested.connect(self._cancel_media_job)
        card.retry_requested.connect(self._retry_media_job)
        card.regenerate_requested.connect(self._regenerate_media_job)
        card.edit_requested.connect(self._on_edit_media_image)
        card.view_project_requested.connect(self._open_project_in_studio)
        self._media_cards[job.job_id] = card
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self.chat_container.adjustSize()
        QTimer.singleShot(10, self.scroll_to_bottom)

    def _on_edit_media_image(self, _job_id: str, media_path: str):
        if media_path and os.path.exists(media_path):
            self.navigate_to("chat")
            self._attach_file_path(media_path)
            self.input.setPlaceholderText("Describe how you want to edit this image...")
            self.input.setFocus()

    def _launch_media_worker(self, job_id: str):
        worker = MediaJobWorker(job_id)
        worker.job_updated.connect(self._on_media_job_updated)
        worker.job_finished.connect(self._on_media_job_finished)
        self._media_workers[job_id] = worker
        self._refresh_jobs_badge()
        worker.start()

    def _on_media_job_updated(self, job):
        cur_sid = self.controller.manager.current_session_id or ""
        if not job.session_id or job.session_id == cur_sid:
            card = self._media_cards.get(job.job_id)
            if card:
                card.update_job(job)
        if job.project_id:
            self._active_media_project_id = job.project_id
        self._refresh_jobs_badge()
        if self._gen_center and self._gen_center.isVisible():
            self._gen_center.refresh()

    def _on_media_job_finished(self, job):
        self._on_media_job_updated(job)
        self._media_workers.pop(job.job_id, None)
        self._refresh_jobs_badge()
        if job.stage == "COMPLETED":
            if job.project_id:
                self._active_media_project_id = job.project_id
                if hasattr(self, "video_gen_tab"):
                    self.video_gen_tab._sync_project_views()
            if job.output_files and job.job_type in ("image_gen", "image_edit"):
                self._last_generated_image_path = job.output_files[0]
            rep = (job.plan or {}).get("fidelity_report") or {}
            if rep.get("overall_prompt_fidelity") == "FAIL":
                cur_sid = self.controller.manager.current_session_id or ""
                if not job.session_id or job.session_id == cur_sid:
                    fails = ", ".join(rep.get("critical_failures") or []) or rep.get("explanation", "")
                    self.add_message(
                        f"Prompt fidelity warning: {fails}. Click Regenerate or refine the prompt to adjust.",
                        False,
                    )
                self._set_status("Media Ready (Fidelity Warning)")
            else:
                self._set_status("Media Ready")
        elif job.stage == "FAILED":
            rep = (job.plan or {}).get("fidelity_report") or {}
            if rep.get("overall_prompt_fidelity") == "FAIL":
                cur_sid = self.controller.manager.current_session_id or ""
                if not job.session_id or job.session_id == cur_sid:
                    fails = ", ".join(rep.get("critical_failures") or []) or rep.get("explanation", "") or "subject mismatch"
                    self.add_message(
                        f"Prompt fidelity warning: {fails}. Click Retry on the card or refine the prompt to adjust.",
                        False,
                    )
                self._set_status("Media Failed (Fidelity Mismatch)")
            else:
                self._set_status("Media Job Failed")

    def _resolve_contextual_image_prompt(self, raw_prompt: str) -> tuple[str | None, str]:
        """Resolve underspecified referential prompts ('generate images for these') from chat history."""
        import re as _re
        text = (raw_prompt or "").strip()
        stripped = _re.sub(
            r"\b(okay|ok|good|now|please|can\s+you|could\s+you|generate|create|make|draw|render|show|"
            r"me|the|an?|images?|pictures?|pics?|photos?|manga|panels?|comics?|settings?|for|of|this|that|these|those|them|it)\b",
            "",
            text,
            flags=_re.IGNORECASE,
        )
        stripped = _re.sub(r"[^a-zA-Z0-9]+", " ", stripped).strip()
        has_ref = bool(_re.search(r"\b(these|those|them|that|this|it)\b", text, _re.IGNORECASE))
        if len(stripped) >= 8 and not (has_ref and len(stripped.split()) <= 2):
            return text, ""

        history = getattr(self.controller.manager, "history", None) or []
        recent_ctx = [
            f"{m.get('role', 'user')}: {(m.get('content') or '')[:300]}"
            for m in history[-4:]
            if m.get("content")
        ]
        if not recent_ctx:
            return None, ""

        ctx_joined = " ".join(recent_ctx)
        style_hint = "anime" if any(w in ctx_joined.lower() for w in ("manga", "anime", "hentai")) else ""
        # Extract the most descriptive recent user message from history as fallback
        prev_user = next(
            (m.get("content", "").strip() for m in reversed(history) if m.get("role") == "user" and m.get("content", "").strip()),
            "",
        )
        if not prev_user:
            return None, style_hint
        return prev_user, style_hint

    def _cancel_media_job(self, job_id: str):
        w = self._media_workers.get(job_id)
        if w and w.isRunning():
            w.cancel()

    def _retry_media_job(self, job_id: str):
        old = self.media_controller.job_store.get_job(job_id)
        if not old:
            return
        new_plan = dict(old.plan or {})
        new_plan["seed"] = -1
        new_plan.pop("fidelity_report", None)
        new_job = self.media_controller.job_store.create_job(
            job_type=old.job_type,
            user_request=old.user_request,
            title=old.title,
            session_id=old.session_id,
            project_id=old.project_id,
            plan=new_plan,
        )
        self._insert_media_card(new_job)
        self._launch_media_worker(new_job.job_id)

    def _regenerate_media_job(self, job_id: str):
        old = self.media_controller.job_store.get_job(job_id)
        if not old:
            return
        new_plan = dict(old.plan or {})
        new_plan["seed"] = -1
        rep = new_plan.pop("fidelity_report", None) or {}
        req = old.user_request
        refinement = (rep.get("recommended_prompt_refinement") or "").strip()
        if refinement and refinement.lower() not in req.lower():
            req = f"{req}. {refinement}"
        new_job = self.media_controller.job_store.create_job(
            job_type=old.job_type,
            user_request=req,
            title=old.title,
            session_id=old.session_id,
            plan=new_plan,
        )
        self._insert_media_card(new_job)
        self._launch_media_worker(new_job.job_id)

    def _open_project_in_studio(self, project_id: str):
        if not project_id:
            return
        self.navigate_to("tools")
        if hasattr(self, "tools_tabs") and hasattr(self, "video_gen_tab"):
            self.tools_tabs.setCurrentWidget(self.video_gen_tab)
            self.video_gen_tab._open_project_in_scenes(project_id)

    def _refresh_jobs_badge(self):
        active = sum(
            1 for j in self.media_controller.job_store.list_jobs(limit=30)
            if j.stage in ACTIVE_JOB_STATES
        )
        self.jobs_btn.setText(f"⚡ Jobs ({active})" if active else "⚡ Jobs")

    def open_generation_center(self):
        if self._gen_center is None:
            self._gen_center = GenerationCenterDialog(self.media_controller.job_store, self)
            self._gen_center.cancel_job_requested.connect(self._cancel_media_job)
            self._gen_center.retry_job_requested.connect(self._retry_media_job)
            self._gen_center.view_project_requested.connect(self._open_project_in_studio)
        self._gen_center.refresh()
        self._gen_center.show()
        self._gen_center.raise_()
