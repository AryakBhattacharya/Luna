"""In-app media lightbox overlay (images & videos) rendered inside MainWindow."""

from __future__ import annotations

import os
import threading
from urllib.parse import unquote, urlparse

import httpx
from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class InAppMediaOverlay(QWidget):
    """Full-window in-app lightbox overlay for previewing images and videos without a new window."""

    _image_ready = pyqtSignal(int, bytes)
    _download_done = pyqtSignal(bool, str)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("inAppMediaOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#inAppMediaOverlay { background-color: rgba(8, 10, 18, 232); }")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

        self._items: list[dict] = []
        self._index: int = 0
        self._title: str = ""
        self._output_dir: str = ""
        self._cache: dict[int, bytes] = {}
        self._player = None
        self._audio_out = None
        self._video_widget = None

        self._image_ready.connect(self._on_image_ready)
        self._download_done.connect(self._on_download_done)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 20, 28, 24)
        outer.setSpacing(12)

        # Top header bar
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        self.counter_lbl = QLabel("")
        self.counter_lbl.setStyleSheet("color: #E2E0F5; font-size: 10pt; font-weight: 600; background: transparent;")
        hdr.addWidget(self.counter_lbl)

        self.title_lbl = QLabel("")
        self.title_lbl.setStyleSheet("color: #A6A8BC; font-size: 9.5pt; background: transparent;")
        hdr.addWidget(self.title_lbl, 1)

        self.dl_btn = QPushButton("↓ Download")
        self.dl_btn.setObjectName("secondaryBtn")
        self.dl_btn.clicked.connect(self._download_current)
        hdr.addWidget(self.dl_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("iconBtn")
        self.close_btn.setFixedSize(32, 32)
        self.close_btn.setToolTip("Close (Esc)")
        self.close_btn.clicked.connect(self.close_overlay)
        hdr.addWidget(self.close_btn)
        outer.addLayout(hdr)

        # Center viewer + prev/next navigation
        mid = QHBoxLayout()
        mid.setSpacing(14)

        self.prev_btn = QPushButton("‹")
        self.prev_btn.setFixedSize(40, 56)
        self.prev_btn.setStyleSheet(
            "QPushButton { background: rgba(23,27,43,210); color: #F4F3FA; border: 1px solid #30344A; "
            "border-radius: 10px; font-size: 18pt; font-weight: 700; }"
            "QPushButton:hover { border-color: #A78BFA; background: #252040; }"
        )
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        mid.addWidget(self.prev_btn)

        self.stage = QFrame()
        self.stage.setStyleSheet("background: transparent; border: none;")
        stage_l = QVBoxLayout(self.stage)
        stage_l.setContentsMargins(0, 0, 0, 0)
        stage_l.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.img_lbl = QLabel("")
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_lbl.setStyleSheet("color: #A6A8BC; font-size: 10pt; background: transparent;")
        stage_l.addWidget(self.img_lbl)

        self._init_video_player(stage_l)
        mid.addWidget(self.stage, 1)

        self.next_btn = QPushButton("›")
        self.next_btn.setFixedSize(40, 56)
        self.next_btn.setStyleSheet(self.prev_btn.styleSheet())
        self.next_btn.clicked.connect(lambda: self.step(1))
        mid.addWidget(self.next_btn)
        outer.addLayout(mid, 1)

        # Video play/pause footer
        self.vid_ctrl_row = QHBoxLayout()
        self.vid_ctrl_row.addStretch()
        self.play_btn = QPushButton("▶ Play / Pause")
        self.play_btn.setObjectName("secondaryBtn")
        self.play_btn.clicked.connect(self._toggle_play)
        self.play_btn.hide()
        self.vid_ctrl_row.addWidget(self.play_btn)
        self.vid_ctrl_row.addStretch()
        outer.addLayout(self.vid_ctrl_row)

    def _init_video_player(self, parent_layout: QVBoxLayout) -> None:
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PyQt6.QtMultimediaWidgets import QVideoWidget

            self._video_widget = QVideoWidget()
            self._video_widget.setMinimumSize(480, 320)
            self._video_widget.hide()
            self._player = QMediaPlayer(self)
            self._audio_out = QAudioOutput(self)
            self._player.setAudioOutput(self._audio_out)
            self._player.setVideoOutput(self._video_widget)
            parent_layout.addWidget(self._video_widget)
        except Exception:
            self._video_widget = None
            self._player = None

    def open_items(self, items: list[dict], index: int = 0, title: str = "", output_dir: str = "") -> None:
        if not items:
            return
        self._items = list(items)
        self._index = max(0, min(index, len(items) - 1))
        self._title = title or (items[0].get("title") if items else "") or ""
        self._output_dir = output_dir or (items[0].get("output_dir") if items else "") or ""
        self._cache.clear()
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.setFocus()
        self._render_current()

    def close_overlay(self) -> None:
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
        self.hide()

    def step(self, delta: int) -> None:
        if not self._items:
            return
        self._index = (self._index + delta) % len(self._items)
        self._render_current()

    def _render_current(self) -> None:
        if not self._items:
            return
        it = self._items[self._index]
        self.counter_lbl.setText(f"{self._index + 1} / {len(self._items)}")
        self.title_lbl.setText(self._title[:80])
        has_multi = len(self._items) > 1
        self.prev_btn.setVisible(has_multi)
        self.next_btn.setVisible(has_multi)
        self.dl_btn.setText("↓ Download")
        self.dl_btn.setEnabled(True)

        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass

        is_video = bool(it.get("is_video"))
        url = str(it.get("url") or "")
        if is_video and self._player is not None and self._video_widget is not None:
            self.img_lbl.hide()
            avail = self.size()
            self._video_widget.setMaximumSize(max(400, avail.width() - 180), max(300, avail.height() - 150))
            self._video_widget.show()
            self.play_btn.show()
            self._player.setSource(QUrl(url))
            self._player.play()
        else:
            if self._video_widget is not None:
                self._video_widget.hide()
            self.play_btn.hide()
            self.img_lbl.setPixmap(QPixmap())
            self.img_lbl.setText("Loading preview...")
            self.img_lbl.show()
            if self._index in self._cache:
                self._on_image_ready(self._index, self._cache[self._index])
            else:
                idx_snap = self._index
                threading.Thread(target=self._fetch_bytes, args=(idx_snap, url), daemon=True).start()

    def _fetch_bytes(self, idx: int, url: str) -> None:
        try:
            if url.lower().startswith("file://"):
                lp = unquote(urlparse(url).path)
                if os.name == "nt" and lp.startswith("/") and len(lp) > 2 and lp[2] == ":":
                    lp = lp[1:]
                if os.path.isfile(lp):
                    with open(lp, "rb") as f:
                        self._image_ready.emit(idx, f.read())
                    return
            resp = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12.0, follow_redirects=True)
            if resp.status_code == 200 and resp.content:
                self._image_ready.emit(idx, resp.content)
                return
        except Exception:
            pass
        self._image_ready.emit(idx, b"")

    def _on_image_ready(self, idx: int, data: bytes) -> None:
        if data:
            self._cache[idx] = data
        if idx != self._index or not self.isVisible():
            return
        pm = QPixmap()
        if data and pm.loadFromData(data):
            avail = self.size()
            max_w = max(320, avail.width() - 180)
            max_h = max(240, avail.height() - 140)
            scaled = pm.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.img_lbl.setText("")
            self.img_lbl.setPixmap(scaled)
        else:
            self.img_lbl.setText("Could not load preview.")

    def _toggle_play(self) -> None:
        if self._player is None:
            return
        from PyQt6.QtMultimedia import QMediaPlayer

        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def _download_current(self) -> None:
        if not self._items:
            return
        it = self._items[self._index]
        url = str(it.get("url") or "")
        if not url:
            return
        self.dl_btn.setEnabled(False)
        self.dl_btn.setText("Downloading...")
        is_v = bool(it.get("is_video"))
        idx = int(it.get("index") or (self._index + 1))
        total = len(self._items)
        title = self._title
        out_dir = self._output_dir

        def _run():
            try:
                from services.media_downloader import download_single_extracted_item
                path = download_single_extracted_item(url, is_v, title, idx, total, output_dir=out_dir or None)
                self._download_done.emit(True, path)
            except Exception as exc:
                self._download_done.emit(False, str(exc))

        threading.Thread(target=_run, daemon=True).start()

    def _on_download_done(self, ok: bool, _msg: str) -> None:
        self.dl_btn.setEnabled(True)
        self.dl_btn.setText("✓ Saved" if ok else "Retry ↓")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_overlay()
            return
        if event.key() == Qt.Key.Key_Left:
            self.step(-1)
            return
        if event.key() == Qt.Key.Key_Right:
            self.step(1)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child in (self, self.stage, self.img_lbl) and not self.img_lbl.pixmap():
                self.close_overlay()
                return
            if child is self:
                self.close_overlay()
                return
        super().mousePressEvent(event)
