import datetime
import os
from PyQt6.QtCore import Qt, QSize, QRectF, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPainter
from PyQt6.QtWidgets import (
    QAbstractButton, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QScrollArea, QLineEdit, QPlainTextEdit, QGridLayout, QStackedWidget,
    QCheckBox, QComboBox, QProgressBar, QTextEdit, QFileDialog, QInputDialog,
    QSizePolicy, QButtonGroup, QKeySequenceEdit, QMessageBox
)

from ui.components.luna_logo import LunaLogoWidget
from ui.components.mic_button import MicButton


class ToggleSwitch(QAbstractButton):
    """Discord-style pill toggle switch with Lunar Violet accent and disabled state."""

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(44, 24)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        enabled = self.isEnabled()
        checked = self.isChecked()

        if not enabled:
            track = QColor("#232636")
            border = QColor("#2E3245")
            thumb = QColor("#6E7285")
        elif checked:
            track = QColor("#7C5CFF")
            border = QColor("#9F85FF")
            thumb = QColor("#FFFFFF")
        else:
            track = QColor("#181A27")
            border = QColor("#3A3E52")
            thumb = QColor("#E5E7EB")

        p.setPen(border)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2.0, r.height() / 2.0)

        d = self.height() - 6.0
        x = (self.width() - d - 3.0) if checked else 3.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(thumb)
        p.drawEllipse(QRectF(x, 3.0, d, d))


def _make_scroll_page(inner_widget: QWidget) -> QScrollArea:
    """Wrap a workspace widget in a non-constraining QScrollArea for free resizing."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setMinimumSize(0, 0)
    scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    scroll.setWidget(inner_widget)
    return scroll


def _page_header(title: str, subtitle: str, primary_btn_text: str = None):
    """Build a standard blueprint page header with optional primary action button."""
    row = QHBoxLayout()
    row.setSpacing(12)
    text_col = QVBoxLayout()
    text_col.setSpacing(2)

    t_lbl = QLabel(title)
    t_lbl.setStyleSheet("font-size: 17pt; font-weight: 700; color: #F4F3FA;")
    t_lbl.setWordWrap(True)
    text_col.addWidget(t_lbl)

    s_lbl = QLabel(subtitle)
    s_lbl.setStyleSheet("font-size: 9.5pt; color: #A6A8BC;")
    s_lbl.setWordWrap(True)
    text_col.addWidget(s_lbl)
    row.addLayout(text_col, 1)

    btn = None
    if primary_btn_text:
        btn = QPushButton(primary_btn_text)
        btn.setMinimumHeight(34)
        row.addWidget(btn, 0, Qt.AlignmentFlag.AlignTop)
    return row, btn


class HomeWorkspace(QWidget):
    """01 Home / Dashboard workspace."""

    navigate_requested = pyqtSignal(str)
    prompt_submitted = pyqtSignal(str)
    mic_requested = pyqtSignal()
    attach_requested = pyqtSignal()
    plus_menu_requested = pyqtSignal(object)
    think_toggled = pyqtSignal(bool)
    mode_cleared = pyqtSignal()
    model_menu_requested = pyqtSignal(object)
    quick_action_requested = pyqtSignal(str)
    incognito_toggled = pyqtSignal(bool)
    new_chat_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(18)

        layout.addStretch(1)

        # Hero Brand + Greeting
        hero = QVBoxLayout()
        hero.setSpacing(8)
        hero.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.logo = LunaLogoWidget(size=68, glow=True)
        hero.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignHCenter)

        self.greeting_lbl = QLabel("Good evening")
        self.greeting_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.greeting_lbl.setWordWrap(True)
        self.greeting_lbl.setStyleSheet("font-size: 20pt; font-weight: 700; color: #F4F3FA;")
        hero.addWidget(self.greeting_lbl)

        self.sub_lbl = QLabel("What would you like to build, explore or automate today?")
        self.sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setStyleSheet("font-size: 10pt; color: #A6A8BC;")
        hero.addWidget(self.sub_lbl)
        layout.addLayout(hero)

        # Central Prompt Composer
        composer_wrap = QHBoxLayout()
        composer_wrap.addStretch(1)
        composer = QFrame()
        composer.setObjectName("composerBox")
        composer.setMaximumWidth(680)
        composer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        comp_l = QVBoxLayout(composer)
        comp_l.setContentsMargins(14, 10, 14, 10)
        comp_l.setSpacing(8)

        self.home_input = QLineEdit()
        self.home_input.setObjectName("chatInput")
        self.home_input.setPlaceholderText("Ask Luna anything...")
        self.home_input.returnPressed.connect(self._submit)
        comp_l.addWidget(self.home_input)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.attach_btn = QPushButton("+")
        self.attach_btn.setObjectName("iconBtn")
        self.attach_btn.setFixedSize(30, 30)
        self.attach_btn.setToolTip("More options (attach, image, video, thinking)")
        self.attach_btn.clicked.connect(lambda: self.plus_menu_requested.emit(self.attach_btn))
        bar.addWidget(self.attach_btn)

        self.model_btn = QPushButton("✦ Auto ▾")
        self.model_btn.setObjectName("modelSelectorBtn")
        self.model_btn.clicked.connect(lambda: self.model_menu_requested.emit(self.model_btn))
        bar.addWidget(self.model_btn)

        self.new_chat_btn = QPushButton("+ New Chat")
        self.new_chat_btn.setObjectName("secondaryBtn")
        self.new_chat_btn.setToolTip("Start a fresh conversation")
        self.new_chat_btn.clicked.connect(self.new_chat_requested.emit)
        bar.addWidget(self.new_chat_btn)

        self.incognito_btn = QPushButton("🕶 Temporary")
        self.incognito_btn.setObjectName("pillTabBtn")
        self.incognito_btn.setCheckable(True)
        self.incognito_btn.setToolTip("Temporary Chat: conversations are not saved to memory or history")
        self.incognito_btn.toggled.connect(self.incognito_toggled.emit)
        bar.addWidget(self.incognito_btn)

        self.mode_pill_btn = QPushButton("")
        self.mode_pill_btn.setObjectName("modePillBtn")
        self.mode_pill_btn.setToolTip("Click to return to normal chat")
        self.mode_pill_btn.hide()
        self.mode_pill_btn.clicked.connect(self.mode_cleared.emit)
        bar.addWidget(self.mode_pill_btn)

        self.attach_chip = QLabel("")
        self.attach_chip.setStyleSheet("color: #C4B5FD; font-size: 8.5pt;")
        bar.addWidget(self.attach_chip)
        bar.addStretch()

        self.think_btn = QPushButton("🧠 Think")
        self.think_btn.setObjectName("thinkPillBtn")
        self.think_btn.setCheckable(True)
        self.think_btn.setToolTip("Toggle detailed thinking (reasoning_effort: high)")
        self.think_btn.clicked.connect(lambda checked: self.think_toggled.emit(checked))
        bar.addWidget(self.think_btn)

        self.mic_btn = MicButton()
        self.mic_btn.setFixedSize(32, 32)
        self.mic_btn.clicked.connect(self.mic_requested.emit)
        bar.addWidget(self.mic_btn)

        self.send_btn = QPushButton("→")
        self.send_btn.setObjectName("sendBtn")
        self.send_btn.setFixedSize(36, 30)
        self.send_btn.clicked.connect(self._submit)
        bar.addWidget(self.send_btn)
        comp_l.addLayout(bar)

        composer_wrap.addWidget(composer, 10)
        composer_wrap.addStretch(1)
        layout.addLayout(composer_wrap)

        # 4 Launch Cards (New Chat, Agents, Workflows, Research)
        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(12)
        self._launch_cards = []
        specs = [
            ("new_chat", "💬", "New Chat", "Start a fresh conversation with Luna"),
            ("agents", "🤖", "Agents", "Autonomous AI for complex goals"),
            ("workflows", "⚡", "Workflows", "Chain tools and tasks with AI"),
            ("research", "🔎", "Research", "Deep research with sources"),
        ]
        for target, icon, title, desc in specs:
            card = QFrame()
            card.setObjectName("launchCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            if target == "new_chat":
                card.mousePressEvent = lambda _e: self.new_chat_requested.emit()
            else:
                card.mousePressEvent = lambda _e, t=target: self.navigate_requested.emit(t)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 14, 14, 14)
            cl.setSpacing(6)

            ic_lbl = QLabel(icon)
            ic_lbl.setStyleSheet("font-size: 15pt; color: #C4B5FD; background: transparent;")
            cl.addWidget(ic_lbl)

            t_lbl = QLabel(title)
            t_lbl.setStyleSheet("font-size: 11pt; font-weight: 700; color: #F4F3FA; background: transparent;")
            cl.addWidget(t_lbl)

            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet("font-size: 8.5pt; color: #A6A8BC; background: transparent;")
            cl.addWidget(d_lbl)
            self._launch_cards.append(card)

        self._relayout_cards(4)
        layout.addLayout(self.cards_grid)

        # Quick Actions Row
        qa_row = QHBoxLayout()
        qa_row.setSpacing(8)
        qa_row.addStretch()
        for label, prompt in [
            ("Summarize a file", "attach_and_summarize"),
            ("Analyze data", "Help me analyze a dataset or CSV."),
            ("Start research", "open_research"),
            ("Create a workflow", "open_workflows"),
        ]:
            b = QPushButton(label)
            b.setObjectName("secondaryBtn")
            b.clicked.connect(lambda _, p=prompt: self.quick_action_requested.emit(p))
            qa_row.addWidget(b)
        qa_row.addStretch()
        layout.addLayout(qa_row)

        layout.addStretch(2)
        outer.addWidget(_make_scroll_page(content))

    def _relayout_cards(self, cols: int):
        if getattr(self, "_last_home_cols", None) == cols:
            return
        self._last_home_cols = cols
        while self.cards_grid.count():
            self.cards_grid.takeAt(0)
        for i, card in enumerate(self._launch_cards):
            self.cards_grid.addWidget(card, i // cols, i % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.isVisible():
            return
        w = event.size().width()
        cols = 4 if w >= 720 else (2 if w >= 420 else 1)
        self._relayout_cards(cols)

    def showEvent(self, event):
        super().showEvent(event)
        w = self.width()
        cols = 4 if w >= 720 else (2 if w >= 420 else 1)
        self._relayout_cards(cols)

    def set_incognito_active(self, active: bool):
        if active:
            self.sub_lbl.setText("🕶 Temporary Chat active — messages won't be saved to history or memory.")
            self.sub_lbl.setStyleSheet("font-size: 10pt; color: #C4B5FD; font-weight: 600;")
        else:
            self.sub_lbl.setText("What would you like to build, explore or automate today?")
            self.sub_lbl.setStyleSheet("font-size: 10pt; color: #A6A8BC;")

    def update_greeting(self, name: str = ""):
        hour = datetime.datetime.now().hour
        part = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
        who = name.strip().split()[0] if name.strip() else ""
        self.greeting_lbl.setText(f"{part}, {who}" if who else part)

    def _submit(self):
        text = self.home_input.text().strip()
        if text:
            self.home_input.clear()
            self.prompt_submitted.emit(text)


class AgentsWorkspace(QWidget):
    """03 AI Agents workspace directly hosting Luna's real AgentTab runner."""

    run_agent_requested = pyqtSignal(str, str)

    def __init__(self, agent_tab: QWidget, parent=None):
        super().__init__(parent)
        self.agent_tab = agent_tab
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)

        hdr, _ = _page_header(
            "AI Agents",
            "Autonomous goal execution with live workspace file explorer and step log.",
        )
        outer.addLayout(hdr)
        outer.addWidget(_make_scroll_page(self.agent_tab), 1)


class WorkflowsWorkspace(QWidget):
    """04 Workflows workspace backed by SQLite MemoryStore & SchedulerService."""

    run_workflow_requested = pyqtSignal(str, str)

    BUILTIN_TEMPLATES = [
        ("Morning Briefing", "Fetch weather -> List today's Calendar events -> Summarize unread Gmail & Tasks"),
        ("Workspace Git Digest", "Run git status & recent git log in active workspace -> Summarize pending changes"),
        ("Inbox Triage", "List unread Gmail messages -> Categorize urgent items -> Draft suggested replies"),
    ]

    def __init__(self, memory_store=None, parent=None):
        super().__init__(parent)
        self.memory_store = memory_store
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        hdr, new_btn = _page_header(
            "Workflows",
            "Build and schedule multi-step AI workflows to automate recurring tasks.",
            "+ New Workflow",
        )
        new_btn.clicked.connect(self._create_workflow)
        layout.addLayout(hdr)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(8)
        self._tab_group = QButtonGroup(self)
        for idx, t in enumerate(["My Workflows", "Templates", "Runs"]):
            b = QPushButton(t)
            b.setObjectName("pillTabBtn")
            b.setCheckable(True)
            if idx == 0:
                b.setChecked(True)
            b.clicked.connect(lambda _, name=t: self._set_tab(name))
            self._tab_group.addButton(b)
            tabs_row.addWidget(b)
        tabs_row.addStretch()
        layout.addLayout(tabs_row)

        self._active_tab = "My Workflows"
        self._fallback_workflows = []

        self.cards_layout = QVBoxLayout()
        self.cards_layout.setSpacing(10)
        layout.addLayout(self.cards_layout)
        layout.addStretch()

        self._refresh()
        outer.addWidget(_make_scroll_page(content))

    def _set_tab(self, name: str):
        self._active_tab = name
        self._refresh()

    def _get_workflows(self) -> list:
        if self.memory_store is not None:
            return self.memory_store.list_workflows()
        return self._fallback_workflows

    def _refresh(self):
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if self._active_tab == "Templates":
            for name, steps in self.BUILTIN_TEMPLATES:
                card = QFrame()
                card.setObjectName("lunaCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(16, 14, 16, 14)
                row.setSpacing(12)
                col = QVBoxLayout()
                t = QLabel(name)
                t.setStyleSheet("font-size: 11pt; font-weight: 700; color: #F4F3FA; background: transparent;")
                col.addWidget(t)
                s = QLabel(steps)
                s.setWordWrap(True)
                s.setStyleSheet("font-size: 9pt; color: #A6A8BC; background: transparent;")
                col.addWidget(s)
                row.addLayout(col, 1)
                use_btn = QPushButton("+ Use Template")
                use_btn.setObjectName("secondaryBtn")
                use_btn.clicked.connect(lambda _, n=name, st=steps: self._use_template(n, st))
                row.addWidget(use_btn)
                self.cards_layout.addWidget(card)
            return

        if self._active_tab == "Runs":
            runs = self.memory_store.list_workflow_runs() if self.memory_store is not None else []
            if not runs:
                lbl = QLabel("No workflow runs recorded yet.")
                lbl.setStyleSheet("color: #A6A8BC; padding: 14px;")
                self.cards_layout.addWidget(lbl)
                return
            for r in runs:
                card = QFrame()
                card.setObjectName("lunaCard")
                col = QVBoxLayout(card)
                col.setContentsMargins(16, 12, 16, 12)
                t = QLabel(f"{r['workflow_name']}  •  {r['status']}  •  {r['started_at'][:19]}")
                t.setStyleSheet("font-weight: 600; color: #F4F3FA; background: transparent;")
                col.addWidget(t)
                if r.get("output_preview"):
                    p = QLabel(r["output_preview"])
                    p.setWordWrap(True)
                    p.setStyleSheet("font-size: 8.5pt; color: #A6A8BC; background: transparent;")
                    col.addWidget(p)
                self.cards_layout.addWidget(card)
            return

        workflows = self._get_workflows()
        if not workflows:
            empty = QFrame()
            empty.setObjectName("lunaPanel")
            el = QVBoxLayout(empty)
            el.setContentsMargins(20, 24, 20, 24)
            el.setSpacing(6)
            t = QLabel("No workflows yet")
            t.setStyleSheet("font-size: 11pt; font-weight: 600; color: #F4F3FA; background: transparent;")
            el.addWidget(t)
            s = QLabel("Click '+ New Workflow' or pick a preset from the Templates tab.")
            s.setWordWrap(True)
            s.setStyleSheet("font-size: 9pt; color: #A6A8BC; background: transparent;")
            el.addWidget(s)
            self.cards_layout.addWidget(empty)
            return

        for idx, wf in enumerate(workflows):
            card = QFrame()
            card.setObjectName("lunaCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(16, 14, 16, 14)
            row.setSpacing(12)

            col = QVBoxLayout()
            col.setSpacing(4)
            sched = wf.get("schedule_type", "manual")
            sched_badge = f" [{sched}: {wf.get('schedule_value', '')}]" if sched != "manual" else ""
            title = QLabel(f"{wf['name']}{sched_badge}")
            title.setStyleSheet("font-size: 11pt; font-weight: 700; color: #F4F3FA; background: transparent;")
            col.addWidget(title)

            steps = QLabel(wf["steps"])
            steps.setWordWrap(True)
            steps.setStyleSheet("font-size: 9pt; color: #A6A8BC; background: transparent;")
            col.addWidget(steps)
            row.addLayout(col, 1)

            run_btn = QPushButton("▶ Run")
            run_btn.setObjectName("secondaryBtn")
            run_btn.clicked.connect(lambda _, w=wf: self._trigger_workflow(w))
            row.addWidget(run_btn)

            del_btn = QPushButton("✕")
            del_btn.setObjectName("iconBtn")
            del_btn.setFixedSize(32, 32)
            del_btn.setToolTip("Delete workflow")
            del_btn.clicked.connect(lambda _, w=wf, i=idx: self._delete_workflow(w, i))
            row.addWidget(del_btn)

            self.cards_layout.addWidget(card)

    def _trigger_workflow(self, wf: dict):
        if self.memory_store is not None and wf.get("id"):
            self.memory_store.record_workflow_run(wf["id"], wf["name"], status="started")
        self.run_workflow_requested.emit(wf["name"], wf["steps"])

    def _use_template(self, name: str, steps: str):
        if self.memory_store is not None:
            self.memory_store.create_workflow(name, steps, schedule_type="manual")
        else:
            self._fallback_workflows.insert(0, {"id": "", "name": name, "steps": steps, "schedule_type": "manual"})
        self._active_tab = "My Workflows"
        self._tab_group.buttons()[0].setChecked(True)
        self._refresh()

    def _delete_workflow(self, wf: dict, idx: int):
        if self.memory_store is not None and wf.get("id"):
            self.memory_store.delete_workflow(wf["id"])
        elif 0 <= idx < len(self._fallback_workflows):
            self._fallback_workflows.pop(idx)
        self._refresh()

    def _create_workflow(self):
        name, ok = QInputDialog.getText(self, "New Workflow", "Workflow name:")
        if not ok or not name.strip():
            return
        steps, ok2 = QInputDialog.getText(
            self, "New Workflow", "Steps (e.g. Ingest -> Analyze -> Report):",
            text="Trigger -> Analyze -> Output"
        )
        if not ok2:
            return
        sched, ok3 = QInputDialog.getItem(
            self,
            "Schedule (Optional)",
            "When should this workflow run?",
            ["Manual only", "Daily at 09:00", "Every 60 minutes"],
            0,
            False,
        )
        stype, sval, nxt = "manual", "", ""
        if ok3 and sched != "Manual only":
            from services.scheduler_service import compute_next_run
            if "Daily" in sched:
                stype, sval = "daily_at", "09:00"
            else:
                stype, sval = "interval_minutes", "60"
            nxt = compute_next_run(stype, sval)

        if self.memory_store is not None:
            self.memory_store.create_workflow(
                name.strip(),
                steps.strip() or "Trigger -> AI/Agent -> Output",
                schedule_type=stype,
                schedule_value=sval,
                next_run_at=nxt,
            )
        else:
            self._fallback_workflows.insert(0, {
                "id": "",
                "name": name.strip(),
                "steps": steps.strip() or "Trigger -> AI/Agent -> Output",
                "schedule_type": stype,
                "schedule_value": sval,
            })
        self._refresh()


class KnowledgeWorkspace(QWidget):
    """05 Knowledge Base workspace wired to persistent RAG index, linked directories & memory facts."""

    link_folder_requested = pyqtSignal()
    _index_finished = pyqtSignal(str)

    def __init__(self, memory_store, parent=None):
        super().__init__(parent)
        self.memory_store = memory_store
        self._filter = "All"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        hdr, add_btn = _page_header(
            "Knowledge Base",
            "Your personal and project knowledge for more contextual answers.",
            "+ Add Knowledge",
        )
        add_btn.clicked.connect(self._add_knowledge)
        self.reindex_btn = QPushButton("↻ Re-index")
        self.reindex_btn.setObjectName("secondaryBtn")
        self.reindex_btn.setMinimumHeight(34)
        self.reindex_btn.setToolTip("Index linked folders, documents, and past chats")
        self.reindex_btn.clicked.connect(self._reindex_all)
        hdr.addWidget(self.reindex_btn, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(hdr)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("font-size: 8.5pt; color: #A78BFA;")
        self.status_lbl.hide()
        layout.addWidget(self.status_lbl)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self._group = QButtonGroup(self)
        for idx, cat in enumerate(["All", "Documents", "Folders", "Facts"]):
            b = QPushButton(cat)
            b.setObjectName("pillTabBtn")
            b.setCheckable(True)
            if idx == 0:
                b.setChecked(True)
            b.clicked.connect(lambda _, c=cat: self._set_filter(c))
            self._group.addButton(b)
            filter_row.addWidget(b)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search folders, documents, or remembered facts...")
        self.search_input.textChanged.connect(lambda _: self.refresh())
        filter_row.addWidget(self.search_input, 1)
        layout.addLayout(filter_row)

        self.items_layout = QVBoxLayout()
        self.items_layout.setSpacing(8)
        layout.addLayout(self.items_layout)
        layout.addStretch()

        outer.addWidget(_make_scroll_page(content))
        self._index_finished.connect(self._on_index_finished)
        self.refresh()

    def _set_filter(self, cat: str):
        self._filter = cat
        self.refresh()

    def _on_index_finished(self, msg: str):
        self.reindex_btn.setEnabled(True)
        if msg:
            self.status_lbl.setText(msg)
            self.status_lbl.show()
        self.refresh()

    def _add_knowledge(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Add Knowledge Document", "",
            "Documents (*.pdf *.docx *.xlsx *.xlsm *.pptx *.txt *.md *.csv *.py *.js *.ts *.json *.yaml *.yml);;All Files (*.*)"
        )
        if path:
            import threading
            from services.knowledge_index import KnowledgeIndexer

            self.status_lbl.setText(f"Indexing {os.path.basename(path)}...")
            self.status_lbl.show()

            def _run():
                res = KnowledgeIndexer(self.memory_store).index_file(path, source_type="document", force=True)
                if res.get("status") == "error":
                    self._index_finished.emit(f"Index error: {res.get('error', 'unknown')}")
                else:
                    self._index_finished.emit(f"Indexed {os.path.basename(path)} ({res.get('chunks', 0)} chunks).")

            threading.Thread(target=_run, daemon=True).start()

    def _reindex_all(self):
        import threading
        from services.knowledge_index import KnowledgeIndexer

        self.reindex_btn.setEnabled(False)
        self.status_lbl.setText("Indexing documents, linked folders, and past chats...")
        self.status_lbl.show()

        def _run():
            indexer = KnowledgeIndexer(self.memory_store)
            for doc in self.memory_store.list_knowledge_documents(source_type="document"):
                if doc.get("path"):
                    indexer.index_file(doc["path"], source_type="document", force=True)
            f_stats = indexer.index_linked_directories()
            c_count = indexer.index_chat_sessions()
            self._index_finished.emit(
                f"Index up to date • {f_stats['indexed']} folder file(s) updated, {c_count} chat(s) indexed."
            )

        threading.Thread(target=_run, daemon=True).start()

    def _remove_document(self, doc_id: str):
        self.memory_store.remove_knowledge_document(doc_id)
        self.refresh()

    def _edit_fact(self, key: str, current_val: str):
        new_val, ok = QInputDialog.getText(
            self, "Edit Fact", f"Value for '{key}':", text=current_val
        )
        if ok and new_val.strip():
            self.memory_store.set_fact(key, new_val.strip())
            self.refresh()

    def _delete_fact(self, key: str):
        self.memory_store.delete_fact(key)
        self.refresh()

    def refresh(self):
        while self.items_layout.count():
            item = self.items_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        q = self.search_input.text().strip().lower()
        entries = []

        if self._filter in ("All", "Folders"):
            for d in self.memory_store.get_linked_directories():
                entries.append(("📁", d["label"], f"Project Folder • {d['path']}", "Folders", d["path"], "", None))

        if self._filter in ("All", "Documents"):
            for doc in self.memory_store.list_knowledge_documents(source_type="document"):
                p = doc.get("path", "")
                sz = (os.path.getsize(p) // 1024) if p and os.path.exists(p) else 0
                status = doc.get("status", "indexed")
                chunks = doc.get("chunk_count", 0)
                sub = (
                    f"Error: {doc.get('error', '')} • {p}"
                    if status == "error"
                    else f"Indexed • {chunks} chunks • {sz} KB • {p}"
                )
                entries.append(("📄", doc.get("title", os.path.basename(p)), sub, "Documents", p, doc.get("id", ""), None))

        if self._filter in ("All", "Facts"):
            for k, v in self.memory_store.get_all_facts().items():
                entries.append(("✦", f"{k}: {v}", "Saved Personal Knowledge", "Facts", "", "", (k, v)))

        if not entries:
            empty = QLabel("No knowledge sources match this view. Link a project folder or click '+ Add Knowledge'.")
            empty.setWordWrap(True)
            empty.setStyleSheet("color: #A6A8BC; padding: 18px;")
            self.items_layout.addWidget(empty)
            return

        for icon, title, subtitle, _cat, path, doc_id, fact_pair in entries:
            if q and q not in title.lower() and q not in subtitle.lower():
                continue
            card = QFrame()
            card.setObjectName("lunaCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 12, 14, 12)
            row.setSpacing(12)

            ic = QLabel(icon)
            ic.setStyleSheet("font-size: 14pt; background: transparent;")
            row.addWidget(ic)

            col = QVBoxLayout()
            col.setSpacing(2)
            t = QLabel(title)
            t.setWordWrap(True)
            t.setStyleSheet("font-weight: 600; color: #F4F3FA; background: transparent;")
            col.addWidget(t)
            s = QLabel(subtitle)
            s.setWordWrap(True)
            s.setStyleSheet("font-size: 8.5pt; color: #A6A8BC; background: transparent;")
            col.addWidget(s)
            row.addLayout(col, 1)

            if path and os.path.exists(path):
                open_btn = QPushButton("Open")
                open_btn.setObjectName("secondaryBtn")
                open_btn.clicked.connect(lambda _, p=path: os.startfile(p))
                row.addWidget(open_btn)

            if doc_id:
                rem_btn = QPushButton("✕")
                rem_btn.setObjectName("iconBtn")
                rem_btn.setFixedSize(28, 28)
                rem_btn.setToolTip("Remove from Knowledge Base")
                rem_btn.clicked.connect(lambda _, did=doc_id: self._remove_document(did))
                row.addWidget(rem_btn)

            if fact_pair:
                fk, fv = fact_pair
                edit_btn = QPushButton("✎")
                edit_btn.setObjectName("iconBtn")
                edit_btn.setFixedSize(28, 28)
                edit_btn.setToolTip("Edit fact")
                edit_btn.clicked.connect(lambda _, k=fk, v=fv: self._edit_fact(k, v))
                row.addWidget(edit_btn)

                del_btn = QPushButton("✕")
                del_btn.setObjectName("iconBtn")
                del_btn.setFixedSize(28, 28)
                del_btn.setToolTip("Delete fact")
                del_btn.clicked.connect(lambda _, k=fk: self._delete_fact(k))
                row.addWidget(del_btn)

            self.items_layout.addWidget(card)


class ToolsWorkspace(QWidget):
    """06 Tools workspace embedding MediaDownloaderTab, ImageGenTab, VideoGenTab & tool catalog."""

    open_chat_with_prompt = pyqtSignal(str)
    open_settings_requested = pyqtSignal(int)

    def __init__(self, download_tab: QWidget, image_gen_tab: QWidget, video_gen_tab: QWidget, parent=None):
        super().__init__(parent)
        self.download_tab = download_tab
        self.image_gen_tab = image_gen_tab
        self.video_gen_tab = video_gen_tab

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # Page 0: Tools Grid (Screen 06)
        catalog = QWidget()
        layout = QVBoxLayout(catalog)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        hdr, _ = _page_header(
            "Tools",
            "Powerful tools to extend Luna's capabilities.",
        )
        layout.addLayout(hdr)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self._group = QButtonGroup(self)
        self._filter = "All"
        for idx, cat in enumerate(["All", "Built-in", "Integrations"]):
            b = QPushButton(cat)
            b.setObjectName("pillTabBtn")
            b.setCheckable(True)
            if idx == 0:
                b.setChecked(True)
            b.clicked.connect(lambda _, c=cat: self._set_filter(c))
            self._group.addButton(b)
            filter_row.addWidget(b)
        filter_row.addStretch()
        layout.addLayout(filter_row)

        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self._tools = [
            ("downloads", "⬇", "Media Downloader", "Download media from YouTube, Facebook, Instagram, Threads, X & Reddit", "Built-in"),
            ("image_gen", "🖼", "Image Generation", "Generate images locally via ComfyUI (SDXL / FLUX)", "Built-in"),
            ("video_gen", "🎬", "Video Generation", "Generate videos locally via ComfyUI (Wan 2.1/2.2 / LTX-Video)", "Built-in"),
            ("google_ws", "✦", "Google Workspace", "Connect Gmail, Calendar, Drive & Tasks", "Integrations"),
        ]
        self._tool_cards = []
        self._rebuild_grid(3)
        layout.addLayout(self.grid)
        layout.addStretch()

        self.stack.addWidget(_make_scroll_page(catalog))

        # Embedded tool sub-pages (1: Downloads, 2: Image Gen, 3: Video Gen)
        self.stack.addWidget(self._wrap_subtool("Media Downloader", self.download_tab))
        self.stack.addWidget(self._wrap_subtool("Image Generation", self.image_gen_tab))
        self.stack.addWidget(self._wrap_subtool("Video Generation", self.video_gen_tab))

    def _wrap_subtool(self, title: str, widget: QWidget) -> QWidget:
        wrap = QWidget()
        l = QVBoxLayout(wrap)
        l.setContentsMargins(16, 12, 16, 12)
        l.setSpacing(8)
        bar = QHBoxLayout()
        back = QPushButton("← Back to Tools")
        back.setObjectName("secondaryBtn")
        back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        bar.addWidget(back)
        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 12pt; font-weight: 700; color: #F4F3FA; padding-left: 8px;")
        bar.addWidget(lbl)
        bar.addStretch()
        l.addLayout(bar)
        l.addWidget(_make_scroll_page(widget), 1)
        return wrap

    def _set_filter(self, cat: str):
        self._filter = cat
        cols = 3 if self.width() >= 760 else (2 if self.width() >= 480 else 1)
        self._last_tools_cols = None
        self._rebuild_grid(cols)

    def _rebuild_grid(self, cols: int):
        if getattr(self, "_last_tools_cols", None) == cols:
            return
        self._last_tools_cols = cols
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        visible = [t for t in self._tools if self._filter == "All" or t[4] == self._filter]
        for i, (tid, icon, name, desc, cat) in enumerate(visible):
            card = QFrame()
            card.setObjectName("lunaCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.mousePressEvent = lambda _e, k=tid: self.open_tool(k)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 14, 16, 14)
            cl.setSpacing(6)

            top = QHBoxLayout()
            ic = QLabel(icon)
            ic.setFixedSize(34, 34)
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setStyleSheet("background-color: #20253A; color: #C4B5FD; border-radius: 8px; font-size: 13pt;")
            top.addWidget(ic)
            top.addStretch()
            badge = QLabel(cat)
            badge.setObjectName("platformBadge")
            top.addWidget(badge)
            cl.addLayout(top)

            t_lbl = QLabel(name)
            t_lbl.setStyleSheet("font-size: 10.5pt; font-weight: 700; color: #F4F3FA; background: transparent;")
            cl.addWidget(t_lbl)

            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet("font-size: 8.5pt; color: #A6A8BC; background: transparent;")
            cl.addWidget(d_lbl)

            self.grid.addWidget(card, i // cols, i % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.isVisible():
            return
        w = event.size().width()
        cols = 3 if w >= 760 else (2 if w >= 480 else 1)
        self._rebuild_grid(cols)

    def showEvent(self, event):
        super().showEvent(event)
        w = self.width()
        cols = 3 if w >= 760 else (2 if w >= 480 else 1)
        self._rebuild_grid(cols)

    def open_tool(self, tool_id: str):
        if tool_id == "downloads":
            self.stack.setCurrentIndex(1)
            self.download_tab.url_input.setFocus()
        elif tool_id == "image_gen":
            self.stack.setCurrentIndex(2)
            self.image_gen_tab.refresh_models()
            self.image_gen_tab.prompt_input.setFocus()
        elif tool_id == "video_gen":
            self.stack.setCurrentIndex(3)
            self.video_gen_tab.refresh_models()
            self.video_gen_tab.prompt_input.setFocus()
        elif tool_id == "google_ws":
            self.open_settings_requested.emit(2)
        else:
            prompts = {
                "code_runner": "Run a Python or shell command in my workspace.",
                "data_analysis": "Analyze a data file in my workspace.",
                "web_browser": "Search the web for the latest information on ",
                "file_proc": "Extract and summarize the contents of a file.",
            }
            self.open_chat_with_prompt.emit(prompts.get(tool_id, ""))


class ResearchWorkspace(QWidget):
    """07 Research workspace."""

    research_submitted = pyqtSignal(str, str)  # query, mode

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        hdr, _ = _page_header(
            "Research",
            "Go beyond quick answers with deep, multi-source research.",
        )
        layout.addLayout(hdr)

        # Research Composer Box
        box = QFrame()
        box.setObjectName("composerBox")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(14, 12, 14, 12)
        bl.setSpacing(10)

        self.query_input = QPlainTextEdit()
        self.query_input.setObjectName("chatInput")
        self.query_input.setPlaceholderText("What do you want to research?")
        self.query_input.setFixedHeight(68)
        bl.addWidget(self.query_input)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self._mode = "Deep Research"
        self._mode_group = QButtonGroup(self)
        for idx, m in enumerate(["Deep Research", "Web", "Academic", "Sources"]):
            b = QPushButton(m)
            b.setObjectName("pillTabBtn")
            b.setCheckable(True)
            if idx == 0:
                b.setChecked(True)
            b.clicked.connect(lambda _, mode=m: setattr(self, "_mode", mode))
            self._mode_group.addButton(b)
            bar.addWidget(b)
        bar.addStretch()

        go_btn = QPushButton("→")
        go_btn.setObjectName("sendBtn")
        go_btn.setFixedSize(36, 30)
        go_btn.clicked.connect(self._submit)
        bar.addWidget(go_btn)
        bl.addLayout(bar)
        layout.addWidget(box)

        rec_lbl = QLabel("Recent Research")
        rec_lbl.setStyleSheet("font-size: 11.5pt; font-weight: 700; color: #F4F3FA; margin-top: 6px;")
        layout.addWidget(rec_lbl)

        self.recent_layout = QVBoxLayout()
        self.recent_layout.setSpacing(8)
        layout.addLayout(self.recent_layout)

        self._history = []
        self._refresh_recent()
        layout.addStretch()
        outer.addWidget(_make_scroll_page(content))

    def _submit(self):
        q = self.query_input.toPlainText().strip()
        if not q:
            return
        self.query_input.clear()
        self._history.insert(0, (q, f"Submitted • {self._mode}"))
        self._refresh_recent()
        self.research_submitted.emit(q, self._mode)

    def _refresh_recent(self):
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self._history:
            empty = QLabel("No research queries yet. Enter a topic above to start.")
            empty.setWordWrap(True)
            empty.setStyleSheet("color: #A6A8BC; font-size: 9pt; padding: 8px 0;")
            self.recent_layout.addWidget(empty)
            return
        for title, meta in self._history[:6]:
            card = QFrame()
            card.setObjectName("lunaCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.mousePressEvent = lambda _e, t=title: self.research_submitted.emit(t, self._mode)
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 12, 14, 12)
            col = QVBoxLayout()
            t = QLabel(title)
            t.setWordWrap(True)
            t.setStyleSheet("font-weight: 600; color: #F4F3FA; background: transparent;")
            col.addWidget(t)
            m = QLabel(meta)
            m.setStyleSheet("font-size: 8.5pt; color: #A6A8BC; background: transparent;")
            col.addWidget(m)
            row.addLayout(col, 1)
            self.recent_layout.addWidget(card)


class RunsWorkspace(QWidget):
    """08 Agent Run / Execution Center workspace."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        top_row = QHBoxLayout()
        col = QVBoxLayout()
        self.run_title = QLabel("No Active Run")
        self.run_title.setStyleSheet("font-size: 16pt; font-weight: 700; color: #F4F3FA;")
        self.run_title.setWordWrap(True)
        col.addWidget(self.run_title)
        self.run_meta = QLabel("Start a chat, agent task, or workflow to monitor live execution here.")
        self.run_meta.setStyleSheet("font-size: 9pt; color: #A6A8BC;")
        self.run_meta.setWordWrap(True)
        col.addWidget(self.run_meta)
        top_row.addLayout(col, 1)

        self.status_chip = QLabel("Idle")
        self.status_chip.setObjectName("statusChip")
        top_row.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top_row)

        # Pipeline Steps
        pipe_frame = QFrame()
        pipe_frame.setObjectName("lunaPanel")
        pipe_l = QHBoxLayout(pipe_frame)
        pipe_l.setContentsMargins(16, 14, 16, 14)
        pipe_l.setSpacing(10)
        self._step_labels = []
        for idx, step_name in enumerate(["Ingest", "Plan", "Execute", "Output"]):
            box = QVBoxLayout()
            dot = QLabel(f"●  {step_name}")
            dot.setStyleSheet("color: #A6A8BC; font-weight: 600; background: transparent;")
            box.addWidget(dot)
            self._step_labels.append(dot)
            pipe_l.addLayout(box)
            if idx < 3:
                arr = QLabel("→")
                arr.setStyleSheet("color: #30344A; background: transparent;")
                pipe_l.addWidget(arr)
        pipe_l.addStretch()
        layout.addWidget(pipe_frame)

        # Live Log & Output tabs
        tab_row = QHBoxLayout()
        self.log_btn = QPushButton("Live Log")
        self.log_btn.setObjectName("pillTabBtn")
        self.log_btn.setCheckable(True)
        self.log_btn.setChecked(True)
        self.out_btn = QPushButton("Output")
        self.out_btn.setObjectName("pillTabBtn")
        self.out_btn.setCheckable(True)
        self.log_btn.clicked.connect(lambda: self._switch_view(0))
        self.out_btn.clicked.connect(lambda: self._switch_view(1))
        tab_row.addWidget(self.log_btn)
        tab_row.addWidget(self.out_btn)
        tab_row.addStretch()

        self.cancel_btn = QPushButton("Cancel Run")
        self.cancel_btn.setObjectName("secondaryBtn")
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        tab_row.addWidget(self.cancel_btn)
        layout.addLayout(tab_row)

        self.view_stack = QStackedWidget()
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet("font-family: Consolas, monospace; font-size: 9.5pt;")
        self.log_view.setPlaceholderText("Execution events and tool calls will appear here...")
        self.view_stack.addWidget(self.log_view)

        self.output_view = QTextEdit()
        self.output_view.setReadOnly(True)
        self.output_view.setPlaceholderText("Final run output and artifacts will appear here...")
        self.view_stack.addWidget(self.output_view)
        layout.addWidget(self.view_stack, 1)

        outer.addWidget(_make_scroll_page(content))

    def _switch_view(self, idx: int):
        self.view_stack.setCurrentIndex(idx)
        self.log_btn.setChecked(idx == 0)
        self.out_btn.setChecked(idx == 1)

    def start_run(self, title: str):
        self.run_title.setText(title)
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.run_meta.setText(f"Started at {now}")
        self.status_chip.setText("Running")
        self.status_chip.setObjectName("statusRunning")
        self.status_chip.style().polish(self.status_chip)
        self.log_view.clear()
        self.output_view.clear()
        self.append_log(f"Started: {title}")
        self.set_stage(1)

    def set_stage(self, stage_idx: int):
        for i, lbl in enumerate(self._step_labels):
            if i < stage_idx:
                lbl.setStyleSheet("color: #4ADE80; font-weight: 700; background: transparent;")
            elif i == stage_idx:
                lbl.setStyleSheet("color: #C4B5FD; font-weight: 700; background: transparent;")
            else:
                lbl.setStyleSheet("color: #A6A8BC; font-weight: 600; background: transparent;")

    def append_log(self, msg: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_view.append(f"[{ts}]  {msg}")

    def finish_run(self, output_text: str = "", success: bool = True):
        self.status_chip.setText("Succeeded" if success else "Stopped")
        self.status_chip.setObjectName("statusSuccess" if success else "statusWarning")
        self.status_chip.style().polish(self.status_chip)
        self.set_stage(4 if success else 2)
        if output_text:
            self.output_view.setPlainText(output_text)
        self.append_log("Run completed." if success else "Run stopped.")


class SettingsWorkspace(QWidget):
    """09 Unified Settings workspace consolidating General, AI, Voice, Wake Word, Profile, Integrations & Macros."""

    open_full_settings_requested = pyqtSignal(int)
    settings_applied = pyqtSignal(dict)
    profile_saved = pyqtSignal()
    macros_changed = pyqtSignal()
    macro_triggered = pyqtSignal(str)

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        from ui.components.settings_dialog import SettingsDialog

        voice, device, use_cloning, voice_sample = self.controller.get_voice_settings()
        self._dlg = SettingsDialog(
            voice,
            device,
            use_cloning=use_cloning,
            voice_sample=voice_sample,
            memory_store=self.controller.manager.memory_store,
            embedded=True,
            parent=self,
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        hdr, save_btn = _page_header(
            "Settings",
            "Unified configuration for Luna's models, voice, wake word, profile, accounts, and shortcuts.",
            "Save Settings",
        )
        save_btn.clicked.connect(self.save_settings)
        layout.addLayout(hdr)

        body = QHBoxLayout()
        body.setSpacing(16)

        # Left sub-nav (12 unified categories)
        nav_col = QVBoxLayout()
        nav_col.setSpacing(4)
        self._nav_group = QButtonGroup(self)
        self._sections = [
            "General",
            "Models & AI",
            "Voice & Audio",
            "Wake Word Detection",
            "Conversation & Memory",
            "User Profile",
            "Integrations & Accounts",
            "Appearance & Interface",
            "Data & Privacy",
            "Shortcuts & Macros",
            "Advanced Configuration",
            "About",
        ]
        self._section_buttons: dict[str, QPushButton] = {}
        for idx, sec in enumerate(self._sections):
            b = QPushButton(sec)
            b.setObjectName("sidebarNavBtn")
            b.setCheckable(True)
            b.setMinimumWidth(165)
            if idx == 0:
                b.setChecked(True)
            b.clicked.connect(lambda _, i=idx: self.sub_stack.setCurrentIndex(i))
            self._nav_group.addButton(b)
            self._section_buttons[sec] = b
            nav_col.addWidget(b)
        nav_col.addStretch()
        body.addLayout(nav_col)

        # Right settings pages
        self.sub_stack = QStackedWidget()
        body.addWidget(self.sub_stack, 1)
        layout.addLayout(body, 1)

        # 0: General (Discord-style desktop behavior settings)
        from services.app_lifecycle import (
            is_windows_startup_enabled,
            load_general_settings,
            set_windows_startup,
        )

        gen_cfg = load_general_settings()
        # Reconcile OS startup state if registry was modified externally
        if os.name == "nt":
            os_startup = is_windows_startup_enabled()
            if os_startup != gen_cfg["auto_start"]:
                gen_cfg["auto_start"] = os_startup

        gen = QFrame()
        gen.setObjectName("lunaPanel")
        gl = QVBoxLayout(gen)
        gl.setContentsMargins(22, 20, 22, 20)
        gl.setSpacing(18)

        g_title = QLabel("General")
        g_title.setStyleSheet("font-size: 13pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        gl.addWidget(g_title)

        def _make_toggle_row(title: str, desc: str, switch: ToggleSwitch):
            row_w = QWidget()
            row_w.setStyleSheet("background: transparent;")
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 2, 0, 2)
            rl.setSpacing(16)
            txt_col = QVBoxLayout()
            txt_col.setContentsMargins(0, 0, 0, 0)
            txt_col.setSpacing(3)
            t_lbl = QLabel(title)
            t_lbl.setWordWrap(True)
            t_lbl.setStyleSheet("font-size: 10pt; font-weight: 600; color: #F4F3FA; background: transparent;")
            txt_col.addWidget(t_lbl)
            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setStyleSheet("font-size: 8.5pt; color: #9CA3AF; background: transparent;")
            txt_col.addWidget(d_lbl)
            rl.addLayout(txt_col, 1)
            rl.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            return row_w, t_lbl, d_lbl

        self.auto_start_switch = ToggleSwitch(gen_cfg["auto_start"])
        row1, _, _ = _make_toggle_row(
            "Automatically open Luna when your computer starts.",
            "Register Luna with Windows startup so it launches automatically on sign-in.",
            self.auto_start_switch,
        )
        gl.addWidget(row1)

        self.start_minimized_switch = ToggleSwitch(gen_cfg["start_minimized"])
        row2, self._start_min_title_lbl, self._start_min_desc_lbl = _make_toggle_row(
            "Start Luna minimized",
            "Start Luna in the background, out of your way.",
            self.start_minimized_switch,
        )
        gl.addWidget(row2)

        self.tray_chk = ToggleSwitch(gen_cfg["minimize_to_tray"])
        row3, _, _ = _make_toggle_row(
            "Minimize Luna to System Tray",
            "Clicking X minimizes Luna instead of closing it completely.",
            self.tray_chk,
        )
        gl.addWidget(row3)

        self.general_status_lbl = QLabel("")
        self.general_status_lbl.setWordWrap(True)
        self.general_status_lbl.setStyleSheet("font-size: 8.5pt; color: #FCA5A5; background: transparent;")
        self.general_status_lbl.hide()
        gl.addWidget(self.general_status_lbl)

        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet("background-color: #232638; max-height: 1px;")
        gl.addWidget(div)

        self.notif_chk = ToggleSwitch(gen_cfg["show_notifications"])
        row4, _, _ = _make_toggle_row(
            "Show proactive calendar & timer notifications",
            "Display desktop toast alerts for reminders, timers, and scheduled tasks.",
            self.notif_chk,
        )
        gl.addWidget(row4)

        prof_row = QHBoxLayout()
        prof_row.addWidget(QLabel("Display Name:"))
        self.name_edit = QLineEdit()
        profile = self.controller.manager.memory_store.get_profile()
        self.name_edit.setText(profile.get("nickname") or profile.get("name") or "")
        self.name_edit.setPlaceholderText("Your name for greetings...")
        prof_row.addWidget(self.name_edit, 1)
        save_name_btn = QPushButton("Save")
        save_name_btn.clicked.connect(self._save_profile_name)
        prof_row.addWidget(save_name_btn)
        gl.addLayout(prof_row)
        gl.addStretch()
        self.sub_stack.addWidget(gen)

        self._sync_general_dependencies()
        self.auto_start_switch.toggled.connect(self._on_auto_start_toggled)
        self.start_minimized_switch.toggled.connect(self._on_start_minimized_toggled)
        self.tray_chk.toggled.connect(self._on_minimize_to_tray_toggled)
        self.notif_chk.toggled.connect(self._on_notifications_toggled)

        # 1: Models & AI
        mod_p = QFrame()
        mod_p.setObjectName("lunaPanel")
        ml = QVBoxLayout(mod_p)
        ml.setContentsMargins(18, 16, 18, 16)
        ml.setSpacing(12)
        mt = QLabel("Models & AI  •  Conversation & Routing")
        mt.setStyleSheet("font-size: 12pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        ml.addWidget(mt)
        ml.addWidget(QLabel("Default Conversation Model:"))
        ml.addWidget(self._dlg.model_combo)
        m_note = QLabel(
            "Auto (Split-Brain) routes open conversation to local Magnitude and fast factual/tool tasks to Gemini."
        )
        m_note.setWordWrap(True)
        m_note.setStyleSheet("color: #A6A8BC; background: transparent;")
        ml.addWidget(m_note)
        ml.addStretch()
        self.sub_stack.addWidget(mod_p)

        # 2: Voice & Audio
        voice_p = QFrame()
        voice_p.setObjectName("lunaPanel")
        vl = QVBoxLayout(voice_p)
        vl.setContentsMargins(18, 16, 18, 16)
        vl.setSpacing(12)
        vt = QLabel("Voice & Audio  •  TTS Profile, Microphone & STT")
        vt.setStyleSheet("font-size: 12pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        vl.addWidget(vt)
        vl.addWidget(self._dlg.voice_tab)
        self._dlg.voice_tab.show()
        vl.addStretch()
        self.sub_stack.addWidget(voice_p)

        # 3: Wake Word Detection
        ww_p = QFrame()
        ww_p.setObjectName("lunaPanel")
        wwl = QVBoxLayout(ww_p)
        wwl.setContentsMargins(18, 16, 18, 16)
        wwl.setSpacing(12)
        wwl.addWidget(self._dlg.ww_group)
        wwl.addWidget(self._dlg.alias_group)
        self._dlg.ww_group.show()
        self._dlg.alias_group.show()
        wwl.addStretch()
        self.sub_stack.addWidget(_make_scroll_page(ww_p))

        # 4: Conversation & Memory
        mem_p = self._info_panel(
            "Conversation & Memory",
            "Luna uses relevance-filtered long-term memory and per-session context.\n"
            "Temporary (Incognito) conversations are never persisted to history or memory.",
        )
        self.sub_stack.addWidget(mem_p)

        # 5: User Profile
        self.sub_stack.addWidget(self._dlg.profile_tab)
        self._dlg.profile_tab.show()

        # 6: Integrations & Accounts
        int_p = QWidget()
        il = QVBoxLayout(int_p)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(12)
        self._dlg.media_tab.setMinimumHeight(420)
        il.addWidget(self._dlg.google_tab)
        il.addWidget(self._dlg.media_tab)
        self._dlg.google_tab.show()
        self._dlg.media_tab.show()
        il.addStretch()
        self.sub_stack.addWidget(_make_scroll_page(int_p))

        # 7: Appearance & Interface
        app_p = self._info_panel(
            "Appearance & Interface",
            "Theme: Lunar Violet & Midnight Black (#080A12 / #A78BFA).\n"
            "Adaptive layout collapses the sidebar at narrow widths and remembers your window size.",
        )
        self.sub_stack.addWidget(app_p)

        # 8: Data & Privacy
        dp_p = self._info_panel(
            "Data & Privacy",
            "Conversation history, linked project directories, and memory facts are stored locally on your machine.\n"
            "Use Temporary Chat from Home or Chat for off-the-record sessions.",
        )
        self.sub_stack.addWidget(dp_p)

        # 9: Shortcuts & Macros
        from ui.components.macros import load_macros
        self._macros = load_macros()
        self._macro_rows: dict[str, tuple[QCheckBox, QKeySequenceEdit]] = {}
        self.macros_container = QFrame()
        self.macros_container.setObjectName("lunaPanel")
        self.macros_layout = QVBoxLayout(self.macros_container)
        self.macros_layout.setContentsMargins(18, 16, 18, 16)
        self.macros_layout.setSpacing(10)
        sc_title = QLabel("Shortcuts & Macros")
        sc_title.setStyleSheet("font-size: 12pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        self.macros_layout.addWidget(sc_title)
        self.macros_info_lbl = QLabel(
            "Built-in shortcuts: Ctrl+K (Command Palette) • Ctrl+N (New Chat) • "
            "Ctrl+Shift+N (Link Project) • Ctrl+, (Settings) • Alt+Space (Show/Hide Luna)"
        )
        self.macros_info_lbl.setWordWrap(True)
        self.macros_info_lbl.setStyleSheet("color: #A6A8BC; font-size: 8.5pt; background: transparent;")
        self.macros_layout.addWidget(self.macros_info_lbl)

        for m in self._macros:
            row = QHBoxLayout()
            row.setSpacing(8)
            chk = QCheckBox(m.label)
            chk.setChecked(m.enabled)
            chk.toggled.connect(lambda checked, aid=m.action_id: self._on_macro_toggled(aid, checked))
            row.addWidget(chk, 1)

            seq_edit = QKeySequenceEdit(QKeySequence(m.shortcut) if m.shortcut else QKeySequence())
            seq_edit.setMaximumWidth(150)
            seq_edit.keySequenceChanged.connect(lambda seq, aid=m.action_id: self._on_macro_shortcut_changed(aid, seq))
            row.addWidget(seq_edit)

            run_btn = QPushButton("Run")
            run_btn.setObjectName("secondaryBtn")
            run_btn.setFixedWidth(54)
            run_btn.clicked.connect(lambda _, aid=m.action_id: self.macro_triggered.emit(aid))
            row.addWidget(run_btn)

            self._macro_rows[m.action_id] = (chk, seq_edit)
            self.macros_layout.addLayout(row)

        self.macros_layout.addStretch()
        self.sub_stack.addWidget(_make_scroll_page(self.macros_container))

        # 10: Advanced Configuration
        from utils.paths import get_config_path
        adv_p = self._info_panel(
            "Advanced Configuration",
            f"Model Config: {get_config_path('config/model_config.json')}\n"
            f"Voice Profiles: {get_config_path('config/voice_profiles.json')}\n"
            "All advanced voice, wake-word, model, and account settings are now unified in these sections.",
        )
        self.sub_stack.addWidget(adv_p)

        # 11: About
        about_w = QFrame()
        about_w.setObjectName("lunaPanel")
        al = QVBoxLayout(about_w)
        al.setContentsMargins(20, 20, 20, 20)
        al.setSpacing(10)
        al.addWidget(LunaLogoWidget(size=56, glow=True))
        at = QLabel("Luna Desktop App")
        at.setStyleSheet("font-size: 13pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        al.addWidget(at)
        ad = QLabel("A next-generation AI workspace for chat, agents, workflows, research and knowledge.")
        ad.setWordWrap(True)
        ad.setStyleSheet("color: #A6A8BC; background: transparent;")
        al.addWidget(ad)
        al.addStretch()
        self.sub_stack.addWidget(about_w)

        outer.addWidget(_make_scroll_page(content))

    def _on_macro_toggled(self, action_id: str, checked: bool):
        from ui.components.macros import find_shortcut_conflict, save_macros

        target = next((m for m in self._macros if m.action_id == action_id), None)
        if target is None:
            return
        if checked and target.shortcut:
            conflict = find_shortcut_conflict(self._macros, action_id, target.shortcut)
            if conflict:
                chk, _ = self._macro_rows[action_id]
                chk.blockSignals(True)
                chk.setChecked(False)
                chk.blockSignals(False)
                QMessageBox.warning(
                    self,
                    "Shortcut Conflict",
                    f"'{target.shortcut}' is already assigned to '{conflict}'. Change one shortcut first.",
                )
                return
        target.enabled = bool(checked)
        save_macros(self._macros)
        self.macros_changed.emit()

    def _on_macro_shortcut_changed(self, action_id: str, seq: QKeySequence):
        from ui.components.macros import find_shortcut_conflict, normalize_shortcut, save_macros

        target = next((m for m in self._macros if m.action_id == action_id), None)
        if target is None:
            return
        cand = normalize_shortcut(seq.toString())
        if target.enabled and cand:
            conflict = find_shortcut_conflict(self._macros, action_id, cand)
            if conflict:
                _, seq_edit = self._macro_rows[action_id]
                seq_edit.blockSignals(True)
                seq_edit.setKeySequence(QKeySequence(target.shortcut) if target.shortcut else QKeySequence())
                seq_edit.blockSignals(False)
                QMessageBox.warning(
                    self,
                    "Shortcut Conflict",
                    f"'{cand}' is already assigned to '{conflict}'.",
                )
                return
        target.shortcut = cand
        save_macros(self._macros)
        self.macros_changed.emit()

    def select_section(self, name: str):
        if name in self._sections:
            idx = self._sections.index(name)
            self.sub_stack.setCurrentIndex(idx)
            btn = self._section_buttons.get(name)
            if btn is not None:
                btn.setChecked(True)

    def save_settings(self):
        self._dlg.save_all()
        vals = self._dlg.get_values()
        self.settings_applied.emit(vals)
        self.profile_saved.emit()

    def _info_panel(self, title: str, body: str, btn_text: str = None, callback=None) -> QFrame:
        p = QFrame()
        p.setObjectName("lunaPanel")
        l = QVBoxLayout(p)
        l.setContentsMargins(18, 16, 18, 16)
        l.setSpacing(12)
        t = QLabel(title)
        t.setStyleSheet("font-size: 12pt; font-weight: 700; color: #F4F3FA; background: transparent;")
        l.addWidget(t)
        b = QLabel(body)
        b.setWordWrap(True)
        b.setStyleSheet("color: #A6A8BC; line-height: 1.4; background: transparent;")
        l.addWidget(b)
        if btn_text and callback:
            btn = QPushButton(btn_text)
            btn.setMaximumWidth(240)
            btn.clicked.connect(callback)
            l.addWidget(btn)
        l.addStretch()
        return p

    def _sync_general_dependencies(self):
        dep_ok = self.auto_start_switch.isChecked()
        self.start_minimized_switch.setEnabled(dep_ok)
        self.start_minimized_switch.setCursor(
            Qt.CursorShape.PointingHandCursor if dep_ok else Qt.CursorShape.ForbiddenCursor
        )
        if dep_ok:
            self._start_min_title_lbl.setStyleSheet(
                "font-size: 10pt; font-weight: 600; color: #F4F3FA; background: transparent;"
            )
            self._start_min_desc_lbl.setStyleSheet(
                "font-size: 8.5pt; color: #9CA3AF; background: transparent;"
            )
        else:
            self._start_min_title_lbl.setStyleSheet(
                "font-size: 10pt; font-weight: 600; color: #6B7280; background: transparent;"
            )
            self._start_min_desc_lbl.setStyleSheet(
                "font-size: 8.5pt; color: #525866; background: transparent;"
            )

    def _persist_general_settings(self):
        from services.app_lifecycle import save_general_settings

        save_general_settings(
            {
                "auto_start": self.auto_start_switch.isChecked(),
                "start_minimized": self.start_minimized_switch.isChecked(),
                "minimize_to_tray": self.tray_chk.isChecked(),
                "show_notifications": self.notif_chk.isChecked(),
            }
        )

    def _on_auto_start_toggled(self, checked: bool):
        from services.app_lifecycle import set_windows_startup

        ok, err = set_windows_startup(checked, minimized=self.start_minimized_switch.isChecked())
        if not ok:
            self.auto_start_switch.blockSignals(True)
            self.auto_start_switch.setChecked(not checked)
            self.auto_start_switch.blockSignals(False)
            self.general_status_lbl.setText(f"Could not update Windows startup registration: {err}")
            self.general_status_lbl.show()
        else:
            self.general_status_lbl.hide()
            self._persist_general_settings()
        self._sync_general_dependencies()

    def _on_start_minimized_toggled(self, checked: bool):
        from services.app_lifecycle import set_windows_startup

        if self.auto_start_switch.isChecked():
            ok, err = set_windows_startup(True, minimized=checked)
            if not ok:
                self.general_status_lbl.setText(f"Could not update startup command: {err}")
                self.general_status_lbl.show()
            else:
                self.general_status_lbl.hide()
        self._persist_general_settings()

    def _on_minimize_to_tray_toggled(self, _checked: bool):
        self._persist_general_settings()

    def _on_notifications_toggled(self, _checked: bool):
        self._persist_general_settings()

    def _save_profile_name(self):
        val = self.name_edit.text().strip()
        if val:
            self.controller.manager.memory_store.update_profile({"nickname": val})
            self.profile_saved.emit()
