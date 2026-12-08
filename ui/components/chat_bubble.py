from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QPushButton, QSizePolicy
)
from ui.components.luna_logo import LunaLogoWidget


class ChatBubble(QWidget):
    """Responsive chat message bubble with Lunar Violet & Midnight Black styling."""

    def __init__(self, text, is_user=True):
        super().__init__()
        self._is_user = is_user

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(8)

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.label.setMinimumWidth(40)
        self.label.setMaximumWidth(620)

        if text == "__typing__":
            avatar = LunaLogoWidget(size=24, glow=True)
            outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
            self.label.setText("Luna is thinking...")
            self.label.setStyleSheet(
                "background-color: #171B2B; color: #C4B5FD; border: 1px solid #30344A; "
                "padding: 10px 14px; border-radius: 12px; font-style: italic;"
            )
            outer.addWidget(self.label)
            outer.addStretch()
        elif is_user:
            outer.addStretch()
            self.label.setStyleSheet(
                "background-color: #252040; color: #F4F3FA; border: 1px solid #A78BFA; "
                "padding: 10px 14px; border-radius: 12px;"
            )
            outer.addWidget(self.label)
        else:
            avatar = LunaLogoWidget(size=24, glow=True)
            outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)

            msg_col = QVBoxLayout()
            msg_col.setContentsMargins(0, 0, 0, 0)
            msg_col.setSpacing(4)

            self.label.setStyleSheet(
                "background-color: #111421; color: #F4F3FA; border: 1px solid #30344A; "
                "padding: 10px 14px; border-radius: 12px;"
            )
            msg_col.addWidget(self.label)

            actions_row = QHBoxLayout()
            actions_row.setContentsMargins(2, 0, 0, 0)
            actions_row.setSpacing(6)
            copy_btn = QPushButton("Copy")
            copy_btn.setObjectName("iconBtn")
            copy_btn.setFixedHeight(20)
            copy_btn.setStyleSheet(
                "QPushButton { background: transparent; color: #A6A8BC; font-size: 8pt; padding: 0 6px; border-radius: 4px; }"
                "QPushButton:hover { background: #20253A; color: #F4F3FA; }"
            )
            copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.label.text()))
            actions_row.addWidget(copy_btn)
            actions_row.addStretch()
            msg_col.addLayout(actions_row)

            outer.addLayout(msg_col)
            outer.addStretch()
