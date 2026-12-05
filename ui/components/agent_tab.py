import os
from PyQt6.QtCore import Qt, pyqtSignal, QDir
from PyQt6.QtGui import QFileSystemModel
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QPushButton,
    QFileDialog, QLabel, QLineEdit, QTextEdit, QSpinBox,
    QSplitter, QTreeView
)

from ui.worker import Worker


class AgentTab(QWidget):
    """
    VS Code / Claude Code / Antigravity-style Agent workspace tab with a live
    project File Explorer, active workspace binding, goal runner, and step log.
    """

    status_changed = pyqtSignal(str)
    history_updated = pyqtSignal()
    workspace_changed = pyqtSignal(str)

    def __init__(self, controller, approval_handler, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.memory_store = controller.manager.memory_store
        self.approval_handler = approval_handler
        self._worker = None
        self._is_running = False

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(6, 8, 6, 6)
        root_layout.setSpacing(8)

        # ---- Top Workspace Bar ----
        ws_bar = QHBoxLayout()
        self.ws_label = QLabel("Workspace: (None — link a project folder)")
        self.ws_label.setStyleSheet("font-weight: 600; color: #93C5FD;")
        ws_bar.addWidget(self.ws_label, 1)

        self.link_btn = QPushButton("+ Link Project")
        self.link_btn.clicked.connect(self.link_folder)
        ws_bar.addWidget(self.link_btn)

        self.open_dir_btn = QPushButton("Open Folder")
        self.open_dir_btn.clicked.connect(self._open_active_folder)
        ws_bar.addWidget(self.open_dir_btn)

        ws_bar.addWidget(QLabel("Max Steps:"))
        self.max_steps_spin = QSpinBox()
        self.max_steps_spin.setRange(1, 15)
        self.max_steps_spin.setValue(self.controller.manager.agent_loop.max_steps)
        self.max_steps_spin.valueChanged.connect(self.controller.manager.set_max_steps)
        ws_bar.addWidget(self.max_steps_spin)
        root_layout.addLayout(ws_bar)

        # ---- Main Splitter: File Explorer (Left) | Agent Runner & Log (Right) ----
        splitter = QSplitter(Qt.Orientation.Horizontal)

        explorer_box = QGroupBox("Explorer")
        exp_layout = QVBoxLayout(explorer_box)
        exp_layout.setContentsMargins(6, 12, 6, 6)

        self.fs_model = QFileSystemModel(self)
        self.fs_model.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot)

        self.file_tree = QTreeView()
        self.file_tree.setModel(self.fs_model)
        self.file_tree.setHeaderHidden(True)
        for col in (1, 2, 3):
            self.file_tree.hideColumn(col)
        self.file_tree.doubleClicked.connect(self._on_file_double_clicked)
        exp_layout.addWidget(self.file_tree)

        exp_hint = QLabel("Double-click a file to reference it in your goal.")
        exp_hint.setStyleSheet("color: #6B7280; font-size: 8.5pt;")
        exp_layout.addWidget(exp_hint)
        splitter.addWidget(explorer_box)

        # Right Pane: Quick Actions + Goal Input + Live Log
        runner_widget = QWidget()
        runner_layout = QVBoxLayout(runner_widget)
        runner_layout.setContentsMargins(4, 0, 0, 0)
        runner_layout.setSpacing(8)

        quick_row = QHBoxLayout()
        for label, template in (
            ("List Files", "List the files in this workspace and summarize its structure."),
            ("Organize (Dry Run)", "Run a dry-run file organization on this workspace."),
            ("Git Status", "Run `git status` in this workspace and report changes."),
            ("Daily Briefing", "Give me my daily briefing."),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, t=template: self._run_quick_action(t))
            quick_row.addWidget(btn)
        runner_layout.addLayout(quick_row)

        goal_row = QHBoxLayout()
        self.goal_input = QLineEdit()
        self.goal_input.setPlaceholderText("Ask Luna Agent to inspect, edit, or run tasks in this workspace...")
        self.goal_input.returnPressed.connect(self._on_run_or_stop)
        goal_row.addWidget(self.goal_input, 1)

        self.run_btn = QPushButton("Run Agent")
        self.run_btn.clicked.connect(self._on_run_or_stop)
        goal_row.addWidget(self.run_btn)
        runner_layout.addLayout(goal_row)

        log_group = QGroupBox("Agent Execution Log")
        lg_layout = QVBoxLayout(log_group)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Step-by-step agent planning, tool calls, and results will appear here...")
        lg_layout.addWidget(self.log_view)
        runner_layout.addWidget(log_group, 1)

        splitter.addWidget(runner_widget)
        splitter.setSizes([210, 480])
        root_layout.addWidget(splitter, 1)

        self.set_active_workspace(self.controller.manager.active_workspace)

    def set_active_workspace(self, path: str):
        ws = (path or "").strip()
        if ws and os.path.isdir(ws):
            self.ws_label.setText(f"Workspace: {os.path.basename(ws) or ws}  ({ws})")
            self.fs_model.setRootPath(ws)
            self.file_tree.setRootIndex(self.fs_model.index(ws))
            self.file_tree.setEnabled(True)
            self.open_dir_btn.setEnabled(True)
        else:
            self.ws_label.setText("Workspace: (None — link or select a project folder)")
            self.file_tree.setEnabled(False)
            self.open_dir_btn.setEnabled(False)

    def link_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Link Project Folder for Luna")
        if folder:
            norm = os.path.abspath(folder)
            self.memory_store.add_linked_directory(norm)
            self.controller.manager.set_active_workspace(norm)
            self.set_active_workspace(norm)
            self.workspace_changed.emit(norm)
            self._append_log(f"[Linked & Activated] {norm}")

    def _open_active_folder(self):
        ws = self.controller.manager.active_workspace
        if ws and os.path.isdir(ws):
            os.startfile(ws)

    def _on_file_double_clicked(self, index):
        file_path = self.fs_model.filePath(index)
        ws = self.controller.manager.active_workspace
        if not file_path:
            return
        try:
            rel = os.path.relpath(file_path, ws) if ws else file_path
        except ValueError:
            rel = file_path
        current = self.goal_input.text().strip()
        ref = f"`{rel}`"
        self.goal_input.setText(f"{current} {ref}".strip() if current else f"Inspect {ref} and ")
        self.goal_input.setFocus()

    def _append_log(self, text: str):
        self.log_view.append(text)

    def _set_running(self, active: bool):
        self._is_running = active
        if active:
            self.run_btn.setText("■ Stop")
            self.run_btn.setStyleSheet("background-color: #DC2626; color: #FFFFFF;")
        else:
            self.run_btn.setText("Run Agent")
            self.run_btn.setStyleSheet("")

    def _run_quick_action(self, prompt: str):
        if self._is_running:
            return
        self.goal_input.setText(prompt)
        self.run_goal()

    def _on_run_or_stop(self):
        if self._is_running:
            self.cancel_run()
        else:
            self.run_goal()

    def cancel_run(self):
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
        self._set_running(False)
        self._append_log("[Cancelled by user]")
        self.status_changed.emit("Stopped")

    def run_goal(self):
        if self._is_running:
            return
        goal = self.goal_input.text().strip()
        if not goal:
            return

        ws = self.controller.manager.active_workspace
        self.controller.manager.set_max_steps(self.max_steps_spin.value())
        self._append_log(f"\n=== Goal: {goal} ===")
        if ws:
            self._append_log(f"Workspace: {ws}")

        self._set_running(True)
        self.status_changed.emit("Agent running...")

        self._worker = Worker(self.controller, goal)
        self._worker.step_updated.connect(self._on_step)
        self._worker.approval_requested.connect(
            lambda t, a, tier, desc, w=self._worker: self.approval_handler(w, t, a, tier, desc)
        )
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _on_step(self, msg: str):
        self._append_log(f"  -> {msg}")
        self.status_changed.emit(msg)

    def _on_finished(self, response):
        self._set_running(False)
        self._append_log(f"\n[Luna]\n{response}\n")
        self.status_changed.emit("Idle")
        self.history_updated.emit()
