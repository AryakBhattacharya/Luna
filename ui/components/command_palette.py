from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QLabel
)


class CommandPalette(QDialog):
    """Ctrl+K global search and action launcher."""

    action_triggered = pyqtSignal(str)

    def __init__(self, actions: list[tuple[str, str, str]], parent=None):
        """
        actions: list of (action_id, label, category_hint)
        """
        super().__init__(parent)
        self.setWindowTitle("Command Palette")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setMinimumWidth(420)
        self.setMaximumWidth(560)
        self.setStyleSheet(
            "QDialog { background-color: #111421; border: 1px solid #A78BFA; border-radius: 12px; }"
        )

        self._all_actions = actions
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Type a command or workspace (Home, Chat, Agents, Workflows, Tools...)")
        self.search_input.textChanged.connect(self._filter)
        self.search_input.returnPressed.connect(self._activate_current)
        layout.addWidget(self.search_input)

        self.list_widget = QListWidget()
        self.list_widget.setMaximumHeight(280)
        self.list_widget.itemActivated.connect(self._on_item_activated)
        self.list_widget.itemClicked.connect(self._on_item_activated)
        layout.addWidget(self.list_widget)

        hint = QLabel("Enter to run  •  Esc to close")
        hint.setStyleSheet("color: #A6A8BC; font-size: 8.5pt; padding-left: 4px;")
        layout.addWidget(hint)

        self._filter("")
        self.search_input.setFocus()

    def _filter(self, query: str):
        q = query.strip().lower()
        self.list_widget.clear()
        for action_id, label, cat in self._all_actions:
            if not q or q in label.lower() or q in cat.lower():
                item = QListWidgetItem(f"{label}   —   {cat}")
                item.setData(Qt.ItemDataRole.UserRole, action_id)
                self.list_widget.addItem(item)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _activate_current(self):
        item = self.list_widget.currentItem()
        if item is not None:
            self._on_item_activated(item)

    def _on_item_activated(self, item: QListWidgetItem):
        action_id = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if action_id:
            self.action_triggered.emit(action_id)
