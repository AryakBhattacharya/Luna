import html
import re
import threading
import os
from urllib.parse import unquote, urlparse
import httpx
from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFrame, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QGridLayout, QPushButton, QSizePolicy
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


def _make_download_icon(color: str = "#000000", size: int = 20) -> QIcon:
    """Draw a crisp borderless download icon (arrow + bottom tray bar)."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    cx = size / 2.0
    p.drawLine(int(cx), 3, int(cx), size - 7)
    p.drawLine(int(cx - 5), size - 11, int(cx), size - 6)
    p.drawLine(int(cx + 5), size - 11, int(cx), size - 6)
    p.drawLine(4, size - 3, size - 4, size - 3)
    p.end()
    return QIcon(pm)


class _ClickableImageLabel(QLabel):
    clicked = pyqtSignal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class ChatBubble(QWidget):
    """Responsive chat message bubble with Lunar Violet & Midnight Black styling."""

    _image_loaded = pyqtSignal(int, bytes)
    in_app_preview_requested = pyqtSignal(list, int, str, str)
    _single_dl_done = pyqtSignal(int, bool, str)
    _batch_dl_progress = pyqtSignal(int, int)
    _batch_dl_done = pyqtSignal(bool, str)

    def __init__(self, text, is_user=True, attachment_path: str | None = None, model_meta: dict | None = None):
        super().__init__()
        self._is_user = is_user
        self._model_meta = dict(model_meta) if isinstance(model_meta, dict) and model_meta else None
        self.attr_btn: QPushButton | None = None
        self.attr_detail_lbl: QLabel | None = None
        self._image_labels: list[QLabel] = []
        self._image_urls: list[str] = []
        self._image_bytes: dict[int, bytes] = {}
        self._extracted_media: dict | None = None
        self._tile_dl_btns: dict[int, QPushButton] = {}
        self.download_all_btn: QPushButton | None = None
        self._single_dl_done.connect(self._on_single_dl_done)
        self._batch_dl_progress.connect(self._on_batch_dl_progress)
        self._batch_dl_done.connect(self._on_batch_dl_done)
        self._attachment_preview: QWidget | None = None
        self._is_destroyed = False
        self.destroyed.connect(lambda: setattr(self, "_is_destroyed", True))

        outer = QHBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(8)

        raw_text = text or ""
        self._raw_text = raw_text
        image_urls = [] if (is_user or raw_text == "__typing__") else _MD_IMAGE_RE.findall(raw_text)
        display_text = _ANY_MD_IMAGE_RE.sub("", raw_text).strip() if not is_user else raw_text

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.label = QLabel(display_text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.label.setOpenExternalLinks(True)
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

            self._image_row = QGridLayout()
            self._image_row.setContentsMargins(0, 0, 0, 0)
            self._image_row.setSpacing(8)
            self._image_loaded.connect(self._on_image_loaded)
            msg_col.addLayout(self._image_row)
            if image_urls:
                self._start_image_downloads(image_urls)
            self._msg_col = msg_col

            self.download_all_btn = QPushButton("↓ Download All")
            self.download_all_btn.setObjectName("secondaryBtn")
            self.download_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.download_all_btn.setMaximumWidth(220)
            self.download_all_btn.clicked.connect(self._download_all_extracted)
            self.download_all_btn.hide()
            msg_col.addWidget(self.download_all_btn)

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

            self.attr_btn = QPushButton("")
            self.attr_btn.setObjectName("iconBtn")
            self.attr_btn.setFixedHeight(20)
            self.attr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.attr_btn.setStyleSheet(
                "QPushButton { background: transparent; color: #7E8299; font-size: 8pt; padding: 0 6px; border-radius: 4px; }"
                "QPushButton:hover { background: #1A1E30; color: #C4B5FD; }"
            )
            self.attr_btn.clicked.connect(self._toggle_attribution_details)
            self.attr_btn.hide()
            actions_row.addWidget(self.attr_btn)
            actions_row.addStretch()
            msg_col.addLayout(actions_row)

            self.attr_detail_lbl = QLabel("")
            self.attr_detail_lbl.setWordWrap(True)
            self.attr_detail_lbl.setStyleSheet(
                "color: #8B8FA6; font-size: 7.5pt; padding: 2px 6px; "
                "background-color: #0D101B; border: 1px solid #23273A; border-radius: 6px;"
            )
            self.attr_detail_lbl.hide()
            msg_col.addWidget(self.attr_detail_lbl)
            self.set_model_attribution(self._model_meta)

            outer.addLayout(msg_col)
            outer.addStretch()

    def set_model_attribution(self, model_meta: dict | None) -> None:
        """Display subtle model attribution and extracted media grid under assistant messages only."""
        if self._is_user or self.attr_btn is None or self.attr_detail_lbl is None:
            return
        if not isinstance(model_meta, dict):
            self._model_meta = None
            self.attr_btn.hide()
            self.attr_detail_lbl.hide()
            return
        self._model_meta = dict(model_meta)
        ext_media = model_meta.get("extracted_media")
        if isinstance(ext_media, dict) and ext_media.get("items") and not self._extracted_media:
            self._render_extracted_media(ext_media)
        if not (model_meta.get("display_name") or model_meta.get("model")):
            self.attr_btn.hide()
            self.attr_detail_lbl.hide()
            return
        disp = model_meta.get("display_name") or model_meta.get("model")
        fb_tag = " (Fallback)" if model_meta.get("fallback") else ""
        self.attr_btn.setText(f"Generated by · {disp}{fb_tag}")
        self.attr_btn.show()
        prov = model_meta.get("provider") or "unknown"
        mod_id = model_meta.get("model") or disp
        fb_str = "Yes" if model_meta.get("fallback") else "No"
        self.attr_detail_lbl.setText(f"Provider: {prov}  ·  Model: {mod_id}  ·  Fallback: {fb_str}")

    def _toggle_attribution_details(self) -> None:
        if self.attr_detail_lbl is not None and self._model_meta:
            self.attr_detail_lbl.setVisible(not self.attr_detail_lbl.isVisible())

    def _start_image_downloads(self, image_urls: list[str]) -> None:
        if not image_urls:
            return
        self._image_urls = list(image_urls)
        for idx, url in enumerate(image_urls):
            img_lbl = _ClickableImageLabel()
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setFixedSize(200, 150)
            img_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            img_lbl.setToolTip("Click to view full image")
            img_lbl.setStyleSheet(
                "background-color: #111421; color: #A6A8BC; border: 1px solid #30344A; "
                "border-radius: 10px; font-size: 8pt;"
            )
            img_lbl.clicked.connect(lambda i=idx: self._open_image_lightbox(i))
            img_lbl.hide()
            self._image_labels.append(img_lbl)
            self._image_row.addWidget(img_lbl, idx // 3, idx % 3)
            threading.Thread(target=self._fetch_image, args=(idx, url), daemon=True).start()

    def _render_extracted_media(self, ext_media: dict) -> None:
        """Render extracted images & videos in a 3-column grid with per-item ↓ and Download All."""
        items = ext_media.get("items") or []
        if not items or self._image_labels:
            return
        self._extracted_media = dict(ext_media)
        title = ext_media.get("title") or ext_media.get("platform") or "Media"
        out_dir = ext_media.get("output_dir") or ""
        self._image_urls = [str(it.get("url") or "") for it in items]

        for idx, it in enumerate(items):
            is_v = bool(it.get("is_video"))
            thumb_u = str(it.get("thumb_url") or ("" if is_v else it.get("url") or ""))

            tile = QFrame()
            tile.setStyleSheet("QFrame { background: transparent; border: none; }")
            tl = QGridLayout(tile)
            tl.setContentsMargins(0, 0, 0, 0)

            img_lbl = _ClickableImageLabel()
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setMinimumSize(120, 100)
            img_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            img_lbl.setToolTip("Click to preview in app")
            img_lbl.setStyleSheet("background: transparent; color: #C4B5FD; font-size: 9pt; border: none;")
            if is_v and not thumb_u:
                img_lbl.setFixedSize(200, 150)
                img_lbl.setText(f"▶  Video {idx + 1}")
            img_lbl.clicked.connect(
                lambda i=idx: self.in_app_preview_requested.emit(items, i, title, out_dir)
            )
            tl.addWidget(img_lbl, 0, 0)
            self._image_labels.append(img_lbl)

            if is_v and thumb_u:
                badge = QLabel("▶")
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                badge.setFixedSize(36, 36)
                badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                badge.setStyleSheet(
                    "background-color: rgba(8, 10, 18, 185); color: #F4F3FA; "
                    "border: 1px solid #A78BFA; border-radius: 18px; font-size: 12pt;"
                )
                tl.addWidget(badge, 0, 0, Qt.AlignmentFlag.AlignCenter)

            res_txt = str(it.get("resolution") or "").strip()
            type_tag = "VID" if is_v else "IMG"
            meta_txt = f"{type_tag} · {res_txt}" if res_txt else type_tag
            meta_lbl = QLabel(meta_txt)
            meta_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            meta_lbl.setStyleSheet(
                "background-color: rgba(14, 16, 24, 195); color: #E5E7EB; "
                "border-radius: 6px; padding: 2px 6px; font-size: 7.5pt; font-weight: 600;"
            )
            tl.addWidget(meta_lbl, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

            dl_icon = QPushButton("")
            dl_icon.setIcon(_make_download_icon("#FFFFFF", 17))
            dl_icon.setIconSize(QSize(17, 17))
            dl_icon.setFixedSize(26, 26)
            dl_icon.setCursor(Qt.CursorShape.PointingHandCursor)
            dl_icon.setToolTip("Download this item")
            dl_icon.setStyleSheet(
                "QPushButton { background-color: rgba(24, 26, 36, 200); border: none; "
                "border-radius: 13px; padding: 0px; min-width: 0px; min-height: 0px; }"
                "QPushButton:hover { background-color: rgba(45, 48, 68, 235); }"
            )
            dl_icon.clicked.connect(lambda _, i=idx: self._download_single_extracted(i))
            self._tile_dl_btns[idx] = dl_icon
            tl.addWidget(dl_icon, 0, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)
            dl_icon.raise_()

            self._image_row.addWidget(tile, idx // 3, idx % 3, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            if thumb_u.startswith(("http://", "https://", "file://")):
                threading.Thread(target=self._fetch_image, args=(idx, thumb_u), daemon=True).start()

        if self.download_all_btn is not None:
            if len(items) > 1:
                self.download_all_btn.setText(f"↓ Download All ({len(items)})")
                self.download_all_btn.show()
            else:
                self.download_all_btn.hide()

    def _download_single_extracted(self, idx: int) -> None:
        if not self._extracted_media:
            return
        items = self._extracted_media.get("items") or []
        if not (0 <= idx < len(items)):
            return
        it = items[idx]
        btn = self._tile_dl_btns.get(idx)
        if btn is not None:
            btn.setEnabled(False)
            btn.setText("…")
        title = self._extracted_media.get("title") or self._extracted_media.get("platform") or "Media"
        out_dir = self._extracted_media.get("output_dir") or ""
        total = len(items)

        def _run():
            try:
                from services.media_downloader import download_single_extracted_item
                p = download_single_extracted_item(
                    str(it.get("url") or ""),
                    bool(it.get("is_video")),
                    title,
                    int(it.get("index") or (idx + 1)),
                    total,
                    output_dir=out_dir or None,
                )
                self._single_dl_done.emit(idx, True, p)
            except Exception as exc:
                self._single_dl_done.emit(idx, False, str(exc))

        threading.Thread(target=_run, daemon=True).start()

    def _on_single_dl_done(self, idx: int, ok: bool, msg: str) -> None:
        btn = self._tile_dl_btns.get(idx)
        if btn is not None:
            btn.setEnabled(True)
            btn.setText("✓" if ok else "!")
            btn.setToolTip(f"Saved: {msg}" if ok else f"Failed: {msg}")

    def _download_all_extracted(self) -> None:
        if not self._extracted_media or self.download_all_btn is None:
            return
        items = self._extracted_media.get("items") or []
        if not items:
            return
        self.download_all_btn.setEnabled(False)
        self.download_all_btn.setText(f"Downloading 0/{len(items)}...")
        title = self._extracted_media.get("title") or self._extracted_media.get("platform") or "Media"
        out_dir = self._extracted_media.get("output_dir") or ""

        def _run():
            try:
                from services.media_downloader import download_extracted_batch
                saved = download_extracted_batch(
                    items,
                    title,
                    output_dir=out_dir or None,
                    on_progress=lambda cur, tot: self._batch_dl_progress.emit(cur, tot),
                )
                self._batch_dl_done.emit(True, f"{len(saved)} item(s)")
            except Exception as exc:
                self._batch_dl_done.emit(False, str(exc))

        threading.Thread(target=_run, daemon=True).start()

    def _on_batch_dl_progress(self, cur: int, tot: int) -> None:
        if self.download_all_btn is not None:
            self.download_all_btn.setText(f"Downloading {cur}/{tot}...")

    def _on_batch_dl_done(self, ok: bool, msg: str) -> None:
        if self.download_all_btn is not None:
            self.download_all_btn.setEnabled(True)
            self.download_all_btn.setText(f"✓ Downloaded {msg}" if ok else f"Retry Download All ({msg})")

    def _open_image_lightbox(self, idx: int) -> None:
        if self._extracted_media and self._extracted_media.get("items"):
            items = self._extracted_media["items"]
            title = self._extracted_media.get("title") or ""
            out_dir = self._extracted_media.get("output_dir") or ""
            self.in_app_preview_requested.emit(items, idx, title, out_dir)
            return
        items = [{"url": u, "is_video": False, "index": i + 1} for i, u in enumerate(self._image_urls)]
        if items:
            self.in_app_preview_requested.emit(items, idx, "Image Preview", "")

    def set_final_content(self, raw_text: str) -> None:
        """Finalize typewriter/streamed assistant text and fetch any markdown images."""
        self._raw_text = raw_text or ""
        display_text = _ANY_MD_IMAGE_RE.sub("", self._raw_text).strip()
        self.label.setText(display_text)
        if not self._image_labels:
            urls = _MD_IMAGE_RE.findall(self._raw_text)
            if urls:
                self._start_image_downloads(urls)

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
            self._image_bytes[idx] = data
            scaled = pm.scaled(
                240,
                240,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            lbl.setFixedSize(scaled.size())
            lbl.setPixmap(scaled)
            lbl.setText("")
            lbl.show()
            parent_tile = lbl.parentWidget()
            if isinstance(parent_tile, QFrame) and parent_tile is not self:
                parent_tile.setFixedSize(scaled.size())
        else:
            lbl.hide()
