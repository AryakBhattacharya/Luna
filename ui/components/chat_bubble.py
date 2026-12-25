import html
import re
import threading
import os
from urllib.parse import unquote, urlparse
import httpx
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication, QFrame, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QPushButton, QSizePolicy
)
from ui.components.luna_logo import LunaLogoWidget


_MD_IMAGE_RE = re.compile(r'!\[[^\]]*\]\(((?:https?|file)://[^\s)]+)(?:\s+"[^"]*")?\)')
_ANY_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+\-#.]*)\n(.*?)```", re.DOTALL)
_PREVIEW_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def _highlight_code_html(code: str, lang: str) -> str:
    """Format code using Pygments dark theme HTML, falling back to escaped pre."""
    try:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import TextLexer, get_lexer_by_name

        try:
            lexer = get_lexer_by_name(lang.strip()) if lang and lang.strip() else TextLexer()
        except Exception:
            lexer = TextLexer()

        formatter = HtmlFormatter(noclasses=True, style="monokai", nowrap=False)
        body = highlight(code, lexer, formatter)
        return (
            "<pre style=\"margin:0; font-family:Consolas, 'Cascadia Code', monospace; "
            f"font-size:9pt; white-space:pre-wrap;\">{body}</pre>"
        )
    except Exception:
        return (
            "<pre style=\"margin:0; font-family:Consolas, 'Cascadia Code', monospace; "
            f"font-size:9pt; color:#E2E8F0; white-space:pre-wrap;\">{html.escape(code)}</pre>"
        )


def _split_markdown_blocks(text: str) -> list[tuple[str, str, str]]:
    """Split text into ('text', '', content) and ('code', lang, code) segments."""
    blocks: list[tuple[str, str, str]] = []
    pos = 0
    for m in _CODE_FENCE_RE.finditer(text or ""):
        before = (text[pos:m.start()] or "").strip()
        if before:
            blocks.append(("text", "", before))
        blocks.append(("code", (m.group(1) or "text").strip(), m.group(2).rstrip("\n")))
        pos = m.end()
    tail = (text[pos:] or "").strip()
    if tail:
        blocks.append(("text", "", tail))
    if not blocks and (text or "").strip():
        blocks.append(("text", "", text.strip()))
    return blocks


class _CodeBlockWidget(QFrame):
    """Styled code card with language badge, Copy button, and Pygments highlighting."""

    def __init__(self, lang: str, code: str, parent=None):
        super().__init__(parent)
        self._code = code
        self.setStyleSheet(
            "QFrame { background-color: #0B0E18; border: 1px solid #30344A; border-radius: 10px; }"
        )
        self.setMaximumWidth(720)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        lang_lbl = QLabel((lang or "code").lower())
        lang_lbl.setStyleSheet("color: #A78BFA; font-size: 8pt; font-weight: 600; border: none; background: transparent;")
        hdr.addWidget(lang_lbl)
        hdr.addStretch()

        self.copy_code_btn = QPushButton("Copy code")
        self.copy_code_btn.setFixedHeight(20)
        self.copy_code_btn.setStyleSheet(
            "QPushButton { background: #171B2B; color: #C4B5FD; font-size: 8pt; padding: 0 8px; "
            "border: 1px solid #30344A; border-radius: 5px; }"
            "QPushButton:hover { background: #252040; color: #F4F3FA; }"
        )
        self.copy_code_btn.clicked.connect(self._copy_code)
        hdr.addWidget(self.copy_code_btn)
        layout.addLayout(hdr)

        self.code_label = QLabel(_highlight_code_html(code, lang))
        self.code_label.setTextFormat(Qt.TextFormat.RichText)
        self.code_label.setWordWrap(True)
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.code_label.setStyleSheet("border: none; background: transparent; color: #E2E8F0;")
        layout.addWidget(self.code_label)

    def _copy_code(self):
        QApplication.clipboard().setText(self._code)
        self.copy_code_btn.setText("Copied")


class ChatBubble(QWidget):
    """Responsive chat message bubble with Lunar Violet & Midnight Black styling."""

    _image_loaded = pyqtSignal(int, bytes)

    def __init__(self, text, is_user=True, attachment_path: str | None = None):
        super().__init__()
        self._is_user = is_user
        self._image_labels: list[QLabel] = []
        self._attachment_preview: QWidget | None = None
        self._is_destroyed = False
        self.destroyed.connect(lambda: setattr(self, "_is_destroyed", True))

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(8)

        raw_text = text or ""
        self._raw_text = raw_text
        image_urls = [] if (is_user or raw_text == "__typing__") else _MD_IMAGE_RE.findall(raw_text)[:3]
        display_text = _ANY_MD_IMAGE_RE.sub("", raw_text).strip() if not is_user else raw_text

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.label = QLabel(display_text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.label.setMinimumWidth(0)
        self.label.setMaximumWidth(780)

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
            user_col = QVBoxLayout()
            user_col.setContentsMargins(0, 0, 0, 0)
            user_col.setSpacing(6)

            if attachment_path and os.path.exists(attachment_path):
                ext = os.path.splitext(attachment_path)[1].lower()
                if ext in _PREVIEW_IMAGE_EXTS:
                    pm = QPixmap(attachment_path)
                    if not pm.isNull():
                        thumb = QLabel()
                        thumb.setPixmap(
                            pm.scaled(
                                200,
                                150,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation,
                            )
                        )
                        thumb.setStyleSheet(
                            "background-color: #171B2B; border: 1px solid #A78BFA; "
                            "border-radius: 10px; padding: 4px;"
                        )
                        self._attachment_preview = thumb
                        user_col.addWidget(thumb, 0, Qt.AlignmentFlag.AlignRight)
                else:
                    chip = QFrame()
                    chip.setStyleSheet(
                        "background-color: #1D1A33; border: 1px solid #A78BFA; "
                        "border-radius: 10px; padding: 4px 10px;"
                    )
                    cl = QHBoxLayout(chip)
                    cl.setContentsMargins(8, 4, 8, 4)
                    cl.setSpacing(8)
                    badge = QLabel((ext.lstrip(".") or "FILE").upper()[:5])
                    badge.setStyleSheet(
                        "background-color: #A78BFA; color: #080A12; font-weight: 700; "
                        "font-size: 7.5pt; padding: 2px 6px; border-radius: 5px;"
                    )
                    cl.addWidget(badge)
                    size_kb = max(1, os.path.getsize(attachment_path) // 1024)
                    meta = QLabel(f"{os.path.basename(attachment_path)} · {size_kb} KB")
                    meta.setStyleSheet("color: #E2E0F5; font-size: 8.5pt; background: transparent;")
                    cl.addWidget(meta)
                    self._attachment_preview = chip
                    user_col.addWidget(chip, 0, Qt.AlignmentFlag.AlignRight)

            self.label.setStyleSheet(
                "background-color: #252040; color: #F4F3FA; border: 1px solid #A78BFA; "
                "padding: 10px 14px; border-radius: 12px;"
            )
            user_col.addWidget(self.label, 0, Qt.AlignmentFlag.AlignRight)
            outer.addLayout(user_col)
        else:
            avatar = LunaLogoWidget(size=24, glow=True)
            outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)

            msg_col = QVBoxLayout()
            msg_col.setContentsMargins(0, 0, 0, 0)
            msg_col.setSpacing(6)

            blocks = _split_markdown_blocks(display_text)
            has_code = any(kind == "code" for kind, _, _ in blocks)
            if not has_code:
                self.label.setTextFormat(Qt.TextFormat.MarkdownText)
                self.label.setOpenExternalLinks(True)
                self.label.setStyleSheet(
                    "background-color: #111421; color: #F4F3FA; border: 1px solid #30344A; "
                    "padding: 10px 14px; border-radius: 12px;"
                )
                msg_col.addWidget(self.label)
            else:
                self.label.hide()
                for kind, lang, content in blocks:
                    if kind == "code":
                        msg_col.addWidget(_CodeBlockWidget(lang, content, self))
                    else:
                        prose = QLabel(content)
                        prose.setWordWrap(True)
                        prose.setTextFormat(Qt.TextFormat.MarkdownText)
                        prose.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                        prose.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                        prose.setMaximumWidth(780)
                        prose.setStyleSheet(
                            "background-color: #111421; color: #F4F3FA; border: 1px solid #30344A; "
                            "padding: 10px 14px; border-radius: 12px;"
                        )
                        msg_col.addWidget(prose)

            if image_urls:
                img_row = QHBoxLayout()
                img_row.setContentsMargins(0, 0, 0, 0)
                img_row.setSpacing(8)
                self._image_loaded.connect(self._on_image_loaded)
                for idx, url in enumerate(image_urls):
                    img_lbl = QLabel()
                    img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    img_lbl.setFixedSize(200, 150)
                    img_lbl.setStyleSheet(
                        "background-color: #111421; color: #A6A8BC; border: 1px solid #30344A; "
                        "border-radius: 10px; font-size: 8pt;"
                    )
                    img_lbl.hide()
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
            copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._raw_text))
            actions_row.addWidget(copy_btn)
            actions_row.addStretch()
            msg_col.addLayout(actions_row)

            outer.addLayout(msg_col)
            outer.addStretch()

    def _safe_emit_image(self, idx: int, data: bytes) -> None:
        try:
            if getattr(self, "_is_destroyed", False):
                return
            self._image_loaded.emit(idx, data)
        except RuntimeError:
            pass

    def _fetch_image(self, idx: int, url: str) -> None:
        try:
            if url.lower().startswith("file://"):
                parsed = urlparse(url)
                local_path = unquote(parsed.path)
                if os.name == "nt" and local_path.startswith("/") and len(local_path) > 2 and local_path[2] == ":":
                    local_path = local_path[1:]
                if os.path.isfile(local_path):
                    with open(local_path, "rb") as f:
                        self._safe_emit_image(idx, f.read())
                    return
                self._safe_emit_image(idx, b"")
                return
            resp = httpx.get(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=6,
                follow_redirects=True,
            )
            if resp.status_code == 200 and resp.content:
                self._safe_emit_image(idx, resp.content)
                return
        except Exception:
            pass
        self._safe_emit_image(idx, b"")

    def _on_image_loaded(self, idx: int, data: bytes) -> None:
        if getattr(self, "_is_destroyed", False) or idx < 0 or idx >= len(self._image_labels):
            return
        lbl = self._image_labels[idx]
        if not data:
            lbl.hide()
            return
        pm = QPixmap()
        if pm.loadFromData(data):
            scaled = pm.scaled(
                360,
                220,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            lbl.setFixedSize(scaled.size())
            lbl.setPixmap(scaled)
            lbl.setText("")
            lbl.show()
        else:
            lbl.hide()
