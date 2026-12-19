import re
import threading
import httpx
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QPushButton, QSizePolicy
)
from ui.components.luna_logo import LunaLogoWidget


_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\((https://[^)\s]+)\)")


class ChatBubble(QWidget):
    """Responsive chat message bubble with Lunar Violet & Midnight Black styling."""

    _image_loaded = pyqtSignal(int, bytes)

    def __init__(self, text, is_user=True):
        super().__init__()
        self._is_user = is_user
        self._image_labels: list[QLabel] = []

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(8)

        raw_text = text or ""
        image_urls = [] if (is_user or raw_text == "__typing__") else _MD_IMAGE_RE.findall(raw_text)[:3]
        display_text = _MD_IMAGE_RE.sub("", raw_text).strip() if image_urls else raw_text

        self.label = QLabel(display_text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.label.setMinimumWidth(0)
        self.label.setMaximumWidth(720)

        if raw_text == "__typing__":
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
            msg_col.setSpacing(6)

            self.label.setTextFormat(Qt.TextFormat.MarkdownText)
            self.label.setStyleSheet(
                "background-color: #111421; color: #F4F3FA; border: 1px solid #30344A; "
                "padding: 10px 14px; border-radius: 12px;"
            )
            msg_col.addWidget(self.label)

            if image_urls:
                img_row = QHBoxLayout()
                img_row.setContentsMargins(0, 0, 0, 0)
                img_row.setSpacing(8)
                self._image_loaded.connect(self._on_image_loaded)
                for idx, url in enumerate(image_urls):
                    img_lbl = QLabel("Loading image...")
                    img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    img_lbl.setFixedSize(200, 150)
                    img_lbl.setStyleSheet(
                        "background-color: #111421; color: #A6A8BC; border: 1px solid #30344A; "
                        "border-radius: 10px; font-size: 8pt;"
                    )
                    self._image_labels.append(img_lbl)
                    img_row.addWidget(img_lbl)
                    threading.Thread(
                        target=self._fetch_image, args=(idx, url), daemon=True
                    ).start()
                img_row.addStretch()
                msg_col.addLayout(img_row)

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

    def _fetch_image(self, idx: int, url: str) -> None:
        try:
            resp = httpx.get(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=6,
                follow_redirects=True,
            )
            if resp.status_code == 200 and resp.content:
                self._image_loaded.emit(idx, resp.content)
                return
        except Exception:
            pass
        self._image_loaded.emit(idx, b"")

    def _on_image_loaded(self, idx: int, data: bytes) -> None:
        if idx < 0 or idx >= len(self._image_labels):
            return
        lbl = self._image_labels[idx]
        if not data:
            lbl.hide()
            return
        pm = QPixmap()
        if pm.loadFromData(data):
            scaled = pm.scaled(
                200,
                150,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            lbl.setPixmap(scaled)
            lbl.setText("")
        else:
            lbl.hide()
